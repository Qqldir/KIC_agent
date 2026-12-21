"""근거 인용을 원문과 대조한다 (계획서 §4.11).

목적: 판정이 든 근거가 **실제로 원문에 있는 문장인지** 확인한다. 없으면 근거에서 빼고 확신도를
     낮추며, 근거가 하나도 안 남으면 `needs_review` 로 내린다. 사람에게 '근거'라고 보여 주는 것이
     지어낸 문장이면 에이전트 전체를 못 믿게 되므로, 브리핑 앞에 두는 관문이다.
사용: `from kic_agent import verify`
      `verify.verify_all(conn, findings, as_of='2024-07-02')` -> [Finding]
      python -m kic_agent.verify 2015-01-01 2026-12-31        갈래 A 재생 전체를 검증해 표로
입력: Finding 목록, data/kic.db(reg_units), data/law/(법령 버전 본문)
출력: 근거가 걸러진 Finding 목록 + `Report`(통계)

**왜 필요한가 — 측정으로 확인됐다.** 로컬 LLM(Qwen2.5-1.5B) 판정 실험에서 **근거 인용 32건이
전부 원문 대조에 실패했다(0/32)**. 눈으로 보면 원문과 비슷하지만 공백·어미를 바꾸거나 법령명을
앞에 덧붙인 것이었다(#015). 규칙 판정은 원문을 그대로 떼어 오므로 통과하지만, **LLM 게이트로
바꾸는 순간 이 관문이 유일한 방어선**이 된다.

대조 기준은 **공백을 모두 지운 뒤 부분 문자열**이다. 이 프로젝트의 모든 비교가 `nospace()` 위에서
돌아간다(#010) — PDF 줄바꿈과 법령 JSON의 공백이 서로 다르기 때문이다.

판정을 바꾸는 규칙
  근거 일부가 떨어지면        확신도 × (남은 수 / 전체 수), 이유에 몇 건이 떨어졌는지 적는다
  근거가 하나도 안 남으면     needs_review (확신도 0.3)
  처음부터 근거가 없으면      `needs_change`·`standard_gap` 만 needs_review 로 내린다
                            (no_impact·needs_review 는 근거 없이도 뜻이 통한다)
  `evidence_synth=True`      건너뛴다 — 원문 인용이 아니라 뽑아낸 값의 요약이다(별표 G7)
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field, replace
from functools import lru_cache

from . import config
from .branches.a_law_change import Finding
from .parse import law_json

# 근거가 떨어진 판정에서 확신도가 내려갈 수 있는 바닥
MIN_CONFIDENCE = 0.3
# 근거로 쓸 만한 최소 길이 (공백 제거 기준).
#
# 처음에 10자로 뒀더니 **정상 근거가 떨어졌다**(#027). 보안업무규정 제9조①9호의 본문이
# `9. 대통령경호처장` 인데 공백을 지우면 **9자**다. 원문에 그대로 있는 문구인데 문턱에 걸렸다.
# 법령의 호 본문은 이렇게 짧은 것이 흔하다(기관 이름 열거). 4자로 내렸다 — 그보다 짧은 조각은
# 근거로서 뜻이 없다.
MIN_QUOTE_LEN = 4


def nospace(s: str) -> str:
    return re.sub(r'\s+', '', s or '')


def is_verbatim(quote: str, sources: list[str]) -> bool:
    """`quote` 가 `sources` 중 어느 하나의 **부분 문자열**인가 (공백 무시).

    너무 짧은 조각은 우연히 맞으므로 근거로 인정하지 않는다.
    """
    q = nospace(quote)
    if len(q) < MIN_QUOTE_LEN:
        return False
    return any(q in nospace(src) for src in sources)


@dataclass
class Report:
    """검증 통계. 브리핑과 DEVLOG 표에 쓴다."""
    findings: int = 0
    skipped_synth: int = 0
    quotes: int = 0
    verbatim: int = 0
    dropped: int = 0
    downgraded: int = 0          # 근거가 다 떨어져 needs_review 가 된 건수
    no_evidence: int = 0         # 처음부터 근거가 없던 건수
    unresolved: int = 0          # 대조할 원문을 못 찾은 건수
    examples: list[str] = field(default_factory=list)

    @property
    def rate(self) -> float:
        return self.verbatim / self.quotes if self.quotes else 1.0

    def summary(self) -> str:
        return (f'판정 {self.findings}건 / 근거 {self.quotes}개 중 원문 확인 {self.verbatim}개 '
                f'({self.rate:.0%}) / 떨어짐 {self.dropped}개 / '
                f'needs_review 로 내림 {self.downgraded}건 / '
                f'요약 근거 건너뜀 {self.skipped_synth}건 / 원문 못 찾음 {self.unresolved}건')


# ---------- 대조할 원문 모으기 ----------

@lru_cache(maxsize=64)
def _law_text(law_name: str, effective: str) -> str:
    """법령 한 버전의 조문·별표 본문을 이어 붙인 것. 캐시한다(버전당 최대 2.8MB)."""
    version = law_json.load_version(law_name, effective)
    if version is None:
        return ''
    parts = [u.text for u in version.units]
    parts += [a.text or '' for a in version.annexes]
    return '\n'.join(parts)


def law_sources(law_name: str, due_date: str, as_of: str) -> list[str]:
    """그 판정이 인용할 수 있는 법령 본문들 -> [신 버전 전문, 구 버전 전문].

    갈래 A는 신·구 양쪽에서 근거를 뽑는다(`evidence_law=[구 문구, 신 문구]`). 그래서 **두 버전을
    모두** 원문 후보로 둔다. `due_date` 가 시행일이므로 그 버전이 '신'이고 그 직전이 '구'다.
    `due_date` 가 없으면(갈래 B) `as_of` 시점 시행 버전과 그 직전을 쓴다.
    """
    versions = law_json.versions(law_name)
    if not versions:
        return []
    effs = [eff for eff, _, _ in versions]
    key = (due_date or as_of).replace('-', '')
    if key in effs:
        idx = effs.index(key)
    else:
        earlier = [i for i, e in enumerate(effs) if e <= key]
        if not earlier:
            # 그 시점에 시행된 버전이 없다 — 내규가 법 시행에 앞서 제정된 경우(#021)
            idx = 0
        else:
            idx = earlier[-1]
    want = [effs[idx]] + ([effs[idx - 1]] if idx > 0 else [])
    return [t for t in (_law_text(law_name, e) for e in want) if t]


def reg_sources(conn: sqlite3.Connection, reg_id: str, as_of: str,
                version: str | None = None) -> list[str]:
    """그 날짜에 효력이 있던 KIC 내규 **버전 전체**의 조문 본문.

    조문 하나로 좁히지 않는 이유: 용어 치환 판정(`term_drift`)은 **다른 조문**의 문구를 근거로
    든다(앵커가 든 조문). 버전 전체를 후보로 두면 그런 경우도 대조할 수 있다.
    """
    if not version:
        row = conn.execute(
            'SELECT version_date FROM reg_versions WHERE reg_id = ? AND version_date <= ? '
            'ORDER BY version_date DESC LIMIT 1', (reg_id, as_of[:7])).fetchone()
        if row is None:
            return []
        version = row['version_date']
    rows = conn.execute(
        'SELECT text FROM reg_units WHERE reg_id = ? AND version_date = ?',
        (reg_id, version)).fetchall()
    return ['\n'.join(r['text'] for r in rows)] if rows else []


# ---------- 판정 하나 검증 ----------

def verify_finding(conn: sqlite3.Connection, finding: Finding, as_of: str,
                   report: Report | None = None) -> Finding:
    """근거를 원문과 대조해 걸러낸 Finding 을 돌려준다. 원본은 바꾸지 않는다."""
    rep = report or Report()
    rep.findings += 1
    if finding.evidence_synth:
        rep.skipped_synth += 1
        return finding

    law_src = law_sources(finding.law_name, finding.due_date, as_of) \
        if finding.law_name else []
    # **판정이 본 버전을 그대로 쓴다.** 날짜로 다시 찾으면 월 경계에서 어긋난다(#031).
    reg_src = (reg_sources(conn, finding.reg_id, as_of, finding.reg_version)
               if finding.reg_id else [])

    kept_law, drop_law = _filter(finding.evidence_law, law_src, rep, finding, '법령')
    kept_reg, drop_reg = _filter(finding.evidence_reg, reg_src, rep, finding, 'KIC')
    dropped = drop_law + drop_reg
    had = bool(finding.evidence_law or finding.evidence_reg)

    if not had:
        rep.no_evidence += 1
        # 근거 없이도 뜻이 통하는 판정은 그대로 둔다
        if finding.verdict not in ('needs_change', 'standard_gap'):
            return finding
        rep.downgraded += 1
        return replace(
            finding, verdict='needs_review', confidence=MIN_CONFIDENCE,
            rationale=finding.rationale + ' [검증] 원문 근거가 없어 사람 확인이 필요하다.')

    if not dropped:
        return finding

    if not (kept_law or kept_reg):
        rep.downgraded += 1
        return replace(
            finding, verdict='needs_review', confidence=MIN_CONFIDENCE,
            evidence_law=[], evidence_reg=[],
            rationale=finding.rationale
            + f' [검증] 근거 {len(dropped)}개가 모두 원문에서 확인되지 않아 '
              f'사람 확인으로 돌렸다.')

    total = len(finding.evidence_law) + len(finding.evidence_reg)
    kept = len(kept_law) + len(kept_reg)
    return replace(
        finding, evidence_law=kept_law, evidence_reg=kept_reg,
        confidence=max(MIN_CONFIDENCE, round(finding.confidence * kept / total, 3)),
        rationale=finding.rationale
        + f' [검증] 근거 {total}개 중 {len(dropped)}개가 원문에서 확인되지 않아 뺐다.')


def _filter(quotes: list[str], sources: list[str], rep: Report, finding: Finding,
            side: str) -> tuple[list[str], list[str]]:
    """근거 목록 -> (원문에서 확인된 것, 떨어진 것). 원문이 없으면 **판단하지 않고 그대로 둔다.**"""
    if not quotes:
        return [], []
    if not sources:
        # 받아 둔 버전이 없어 대조 자체가 불가능하다 — '지어냈다'고 볼 근거가 없다(#014 원칙).
        rep.unresolved += 1
        return list(quotes), []
    kept, dropped = [], []
    for q in quotes:
        rep.quotes += 1
        if is_verbatim(q, sources):
            rep.verbatim += 1
            kept.append(q)
        else:
            rep.dropped += 1
            dropped.append(q)
            if len(rep.examples) < 10:
                rep.examples.append(
                    f'{finding.reg_id} {finding.article_key} [{side}] {q[:70]}')
    return kept, dropped


def verify_all(conn: sqlite3.Connection, findings: list[Finding], as_of: str,
               report: Report | None = None) -> list[Finding]:
    """판정 목록을 검증한다. 파이프라인 [3단계]."""
    rep = report if report is not None else Report()
    return [verify_finding(conn, f, as_of, rep) for f in findings]


if __name__ == '__main__':
    import sys

    from .pipeline import run_range
    from .store import db

    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    start, end = (args + ['2015-01-01', '2026-12-31'])[:2] if len(args) < 2 else args[:2]
    with db.connect() as conn:
        # **검증 전·후를 같은 조건으로 비교한다.** 검증은 파이프라인 안에서 판정과 같은 날짜를
        # 기준으로 돈다(`verify_evidence=True`) — 그래야 as_of 가 어긋나지 않는다(#027).
        found = run_range(start, end, conn=conn)
        rep = Report()
        out = run_range(start, end, conn=conn, verify_evidence=True, report=rep)
        config.say(f'{start} ~ {end}')
        config.say(rep.summary())
        for verdict in ('needs_change', 'standard_gap', 'no_impact', 'needs_review'):
            before = len([f for f in found if f.verdict == verdict])
            after = len([f for f in out if f.verdict == verdict])
            if before or after:
                mark = '' if before == after else f'  ({before - after:+d} 변화)'
                config.say(f'  {verdict:<20} {before} -> {after}{mark}')
        if rep.examples:
            config.say('\n원문에서 확인되지 않은 근거 (최대 10개)')
            for e in rep.examples:
                config.say(f'  · {e}')
