"""갈래 C — 새로 생긴(또는 전부개정된) 법령이 KIC와 관련 있나 (B14, 계획서 §4.10).

목적: 위임 사슬만 따라가면 놓치는 법령을 잡는다. 공직자의 이해충돌 방지법은 KIC 근거법 아래가
     아니라 '공공기관 전체'에 적용되는 법이라, 적용 대상으로 걸러야 보인다(#005).
사용: `from kic_agent.branches import c_new_law`
      python -m kic_agent.branches.c_new_law 2021-05-18
입력: data/law/new/<날짜>/ (sources.law_api.fetch_day 가 받아 둔 목록+본문), config/relevance.json
출력: Stage1Result 목록 / Finding 목록 (new_article_needed 포함)

두 단계로 나눈 이유: 하루 공포량이 0~80건이고 대부분 무관하다(2021-05-18은 78건 중 KIC 관련이
한 줌이다). **1단계는 본문만 읽는 싸고 설명 가능한 규칙 점수**로 걸러, 비싼 2단계(조문 역검색)를
소수에만 돌린다. 점수 항목이 그대로 사람에게 보이는 근거가 된다.

  1단계 적용 대상 · 소관부처 · 인용 그래프 · 제개정이유 키워드 · 기관 의무 조문 유무
  2단계 기관 의무 조문을 뽑아 KIC 조문을 **거꾸로** 검색 ->
        맞는 KIC 조문이 있으면 연결 후보(+갈래 A), 없으면 **내규 신설 필요**
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .. import config
from ..link import semantic
from ..parse import law_json
from ..parse.law_json import LawUnit, LawVersion
from .a_law_change import Finding

# '소속기관장은 … 하여야 한다' 꼴. 기관에 의무를 지우는 조문을 찾는다.
#
# 처음엔 끝이 '한다'로 끝나는 것을 모두 잡았는데, **정의 조항이 전부 걸렸다**(#016).
# `"항공기"란 … 기기를 말한다.` 도 '한다'로 끝난다. 항공안전법 '의무 조문 16개'의 실체가
# 제2조 정의 호들이었고, 근로기준법은 91개가 잡혔다. 그래서
#   ① 의무 양태만 본다 (하여야 한다 / 해야 한다 / 하여야 하며). 평서형 '한다'는 뺀다.
#   ② '말한다'로 끝나는 정의문은 뺀다.
#   ③ 정의·목적 조항과 호 단위는 아예 보지 않는다.
DUTY_TAIL = re.compile(r'(하여야\s*한다|해야\s*한다|하여야\s*하며|하여야\s*하고)\s*[.。]?\s*$')
DEFINITION = re.compile(r'(말한다|이라\s*한다|라\s*한다)\s*[.。]?\s*$')
SKIP_TITLES = ('정의', '목적', '용어의 정의', '용어의 뜻', '약칭')

# 법이 '공공기관'·'공직자'를 **스스로 정의**하면 그 법의 적용 대상이 공공기관 전체라는 뜻이다.
# 단순 등장과 구별해야 한다 — 항공안전법·점자법도 딴 정의에서 「공공기관의 운영에 관한 법률」을
# 스쳐 인용한다(#016).
DEFINES_TARGET = re.compile(r'[“"\'「]\s*(공공기관|공직자|기관장|소속기관장)\s*[”"\'」]\s*(이)?란')


@lru_cache(maxsize=1)
def rules() -> dict:
    return json.loads((config.ROOT / 'config' / 'relevance.json').read_text(encoding='utf-8'))


@dataclass
class Stage1Result:
    law_name: str
    law_id: str
    mst: str
    kind: str                  # 법령구분명
    change_kind: str           # 제개정구분명
    ministry: str
    promulgated: str
    effective: str
    score: float
    reasons: list[str] = field(default_factory=list)
    path: str = ''

    @property
    def passed(self) -> bool:
        return self.score >= rules()['threshold']

    def line(self) -> str:
        return (f'{self.score:4.1f} {"통과" if self.passed else "탈락"} '
                f'{self.law_name} ({self.kind}/{self.change_kind}, {self.ministry}) '
                f'— {", ".join(self.reasons) or "해당 없음"}')


def _definition_text(version: LawVersion) -> str:
    """정의·적용범위 조항(앞쪽 조문 5개)의 글. 적용 대상은 대개 제2·3조에 있다."""
    units = [u for u in version.units if u.jo <= 5]
    return ' '.join(u.body for u in units)


def duty_units(version: LawVersion) -> list[LawUnit]:
    """기관에 의무를 지우는 조문 단위. '소속기관장은 … 하여야 한다' 꼴.

    정의·목적 조항과 호 단위는 보지 않는다 — 정의문이 '…을 말한다'로 끝나 의무로 오인됐다(#016).
    """
    subjects = rules()['duty_subjects']
    out = []
    for u in version.units:
        if u.ho:                                   # 호는 대개 열거·정의다
            continue
        if any(t in (u.jo_title or '') for t in SKIP_TITLES):
            continue
        body = u.body
        if DEFINITION.search(body) or not DUTY_TAIL.search(body):
            continue
        if any(s in body for s in subjects):
            out.append(u)
    return out


def score_relevance(version: LawVersion, row: dict | None = None) -> tuple[float, list[str]]:
    """1단계 규칙 점수 -> (점수, 근거 목록). 항목이 그대로 사람에게 보이는 설명이 된다.

    가중치를 2021-05-18 공포 78건으로 맞췄다(#016). 처음에는 '공공기관'이 어디든 나오면
    점수를 줘서 37/77이 통과했다(항공안전법·점자법·체육시설법까지). 지금은
      - 법이 **스스로** '공공기관'·'공직자'를 정의하는지 (적용 대상이 공공기관 전체라는 뜻)
      - '한국투자공사'·'금융회사'를 직접 가리키는지
      - 기관장에게 **의무**를 지우는 조문이 있는지
    를 강한 신호로, 부처·인용·제개정이유는 약한 보조 신호로 쓴다.
    """
    r = rules()
    w = r['weights']
    score, reasons = 0.0, []
    body = ' '.join(u.body for u in version.units)

    if DEFINES_TARGET.search(body):
        score += w['defines_target']
        found = DEFINES_TARGET.search(body).group(1)
        reasons.append(f'적용대상을 스스로 정의("{found}")')

    strong = [k for k in r['names_kic_strong'] if k in body]
    weak = [k for k in r['names_kic_weak'] if k in body]
    if strong:
        score += w['names_kic_strong']
        reasons.append(f'직접 지목({", ".join(strong)})')
    elif weak:
        score += w['names_kic_weak']
        reasons.append(f'공공기관 용어({", ".join(weak[:2])})')

    ministry = version.ministry or (row or {}).get('소관부처명', '')
    if any(m in ministry for m in r['ministries']):
        score += w['ministry']
        reasons.append(f'핵심 소관부처({ministry})')
    elif any(m in ministry for m in r.get('ministries_weak', [])):
        score += w['ministry_weak']
        reasons.append(f'관련 소관부처({ministry})')

    linked = [name for name in semantic.vocabulary_names() if name in body]
    if linked:
        score += w['cites_linked_law']
        reasons.append(f'연결DB 법령 인용({len(linked)}개)')

    change_kind = version.change_kind or (row or {}).get('제개정구분명', '')
    if '타법개정' in change_kind:
        score += w['amends_other_law']
        reasons.append('타법개정')

    reason_hits = [k for k in r['reason_keywords'] if k in version.reason]
    if reason_hits:
        score += w['reason_keyword']
        reasons.append(f'제개정이유({", ".join(reason_hits[:3])})')

    duties = duty_units(version)
    if duties:
        score += w['institution_duty']
        reasons.append(f'기관장 의무 조문 {len(duties)}개')

    return round(score, 2), reasons


@lru_cache(maxsize=8)
def known_law_ids(as_of: str) -> frozenset[str]:
    """`as_of` 시점에 이미 연결 DB에 있던 법령ID.

    **재생 누수를 막는 장치다.** 지금 law_pool 에는 공직자의 이해충돌 방지법이 들어 있지만,
    2021-05-18에는 KIC 이해충돌 세칙이 존재하지 않아 그 연결도 없었다. 그 시점에 있던
    내규 버전에서 명시적 인용을 다시 뽑아 '그때 알고 있던 법령'만 센다.
    이미 알던 법령이 바뀌는 것은 **갈래 A**가 맡는다. 갈래 C는 모르던 법령만 본다.
    """
    from ..link import explicit
    from ..parse.regulation_pdf import version_date
    ym = as_of[:7]
    ids = set()
    for reg_id in config.REGULATIONS:
        pdfs = sorted((version_date(p.name), p) for p in (config.DATA / reg_id).glob('*.pdf')
                      if version_date(p.name))
        pick = next((p for v, p in reversed(pdfs) if v <= ym), None)
        if pick is None:
            continue
        for c in explicit.extract_regulation(pick, reg_id):
            if c.law_id:
                ids.add(c.law_id)
    return frozenset(ids)


def stage1(day: str, verbose: bool = True) -> list[Stage1Result]:
    """그날 공포된 법령을 전부 점수 매긴다. 본문이 없는 것(부령 등)은 목록 정보만으로 본다."""
    folder = config.LAW_DIR / 'new' / day
    listing = folder / 'list.json'
    if not listing.exists():
        raise FileNotFoundError(f'{listing} 가 없다. 먼저: '
                                f'python -m kic_agent.sources.law_api {day}')
    rows = json.loads(listing.read_text(encoding='utf-8'))
    seen, out = set(), []
    for row in rows:
        key = (row.get('법령ID'), row.get('시행일자'))
        if key in seen:
            continue
        seen.add(key)
        path = folder / f'{row["법령일련번호"]}_{row["시행일자"]}.json'
        if not path.exists():
            continue                      # 본문을 안 받은 법령구분(부령 등)은 건너뛴다
        version = law_json.load(path)
        score, reasons = score_relevance(version, row)
        out.append(Stage1Result(
            law_name=version.name or row.get('법령명한글', ''), law_id=version.law_id,
            mst=version.mst, kind=row.get('법령구분명', ''),
            change_kind=version.change_kind or row.get('제개정구분명', ''),
            ministry=version.ministry or row.get('소관부처명', ''),
            promulgated=version.promulgated, effective=version.effective,
            score=score, reasons=reasons, path=str(path)))
    out.sort(key=lambda s: -s.score)
    if verbose:
        passed = sum(1 for s in out if s.passed)
        config.say(f'[1단계] {day} 본문 {len(out)}건 중 통과 {passed}건 '
              f'(문턱 {rules()["threshold"]})')
    return out


# ---------- 2단계: 기관 의무 조문 -> KIC 조문 역검색 ----------

def kic_pool(as_of: str) -> list[semantic.Unit]:
    """그 시점에 **있던** KIC 내규 조문 전체. 역검색의 후보 풀이다.

    `strict=True` 가 핵심이다. 그 시점에 아직 제정되지 않은 내규는 넣지 않는다 —
    처음엔 느슨하게 둬서 2021-05-18 재생에 2022-05 제정 이해충돌 세칙이 섞였다(#016).
    '그때 없던 내규'를 답으로 쓰면 '내규 신설 필요'를 못 내고 연결 후보를 내 버린다.
    """
    version = as_of[:7]
    pool = []
    for reg_id in sorted(config.REGULATIONS):
        pool += semantic.reg_units(reg_id, version, strict=True)
    return pool


def stage2(result: Stage1Result, as_of: str, topk: int = 3,
           verbose: bool = True) -> list[Finding]:
    """기관 의무 조문마다 KIC 조문을 거꾸로 찾는다.

    맞는 KIC 조문이 있으면 needs_review(연결 후보 + 갈래 A로 넘길 것),
    **기관 의무인데 맞는 KIC 조문이 없으면 new_article_needed** — G4가 이 경우다.
    """
    version = law_json.load(Path(result.path))
    duties = duty_units(version)
    pool = kic_pool(as_of)
    if not duties or not pool:
        return []
    retriever = semantic.default_retriever()
    retriever.fit([u.context for u in pool])
    out: list[Finding] = []
    for duty in duties:
        hits = semantic.search(duty.body, pool, retriever, topk=topk, fitted=True)
        matched = []
        for score, unit in hits:
            relation, confidence, why = semantic.rule_relation(unit.text, duty.body)
            if relation != 'none':
                matched.append((relation, confidence, why, unit, score))
        common = dict(branch='C', relation_type='wording', law_name=result.law_name,
                      law_unit=duty.label, due_date=_iso(result.effective),
                      link_method='semantic', evidence_law=[duty.text])
        if matched:
            relation, confidence, why, unit, score = matched[0]
            out.append(Finding(
                reg_id=unit.source, article_key=unit.key[0], hang=unit.key[1] or 0,
                verdict='needs_review', confidence=confidence,
                evidence_reg=[unit.text],
                rationale=(f'새 법령 {result.law_name} {duty.label}가 기관에 의무를 지운다. '
                           f'대응할 수 있는 KIC 조문은 {unit.source} {unit.label}로 보인다({why}). '
                           f'연결을 확정하고 갈래 A로 넘길지 사람이 판단해야 한다.'),
                **common))
        else:
            best = hits[0][1] if hits else None
            out.append(Finding(
                reg_id='', article_key='', hang=0,
                verdict='new_article_needed', confidence=0.7,
                evidence_reg=[best.text] if best else [],
                rationale=(f'새 법령 {result.law_name} {duty.label}가 기관에 의무를 지우는데 '
                           f'대응하는 KIC 내규 조문이 없다. **내규 신설이 필요하다.** '
                           f'(가장 가까운 것: '
                           f'{best.source + " " + best.label if best else "없음"})'),
                **common))
    if verbose:
        need = sum(1 for f in out if f.verdict == 'new_article_needed')
        config.say(f'  [2단계] {result.law_name}: 기관 의무 조문 {len(duties)}개 '
              f'-> 신설 필요 {need}건 / 연결 후보 {len(out) - need}건')
    return out


def aggregate(findings: list[Finding]) -> list[Finding]:
    """`new_article_needed` 를 법령 단위로 묶는다.

    조문별로 내면 하루 브리핑에 31건이 쏟아진다(2021-05-18). 사람이 할 일은 조문 18개를
    따로 보는 것이 아니라 **'이 법에 대응하는 내규를 만들 것인가'** 하나를 정하는 것이다.
    (실제로 KIC는 2022-05에 세칙 하나를 제정해 12개 조문을 만들었다.)
    연결 후보(needs_review)는 조문마다 판단이 다르므로 묶지 않는다.
    """
    out = [f for f in findings if f.verdict != 'new_article_needed']
    groups: dict[str, list[Finding]] = {}
    for f in findings:
        if f.verdict == 'new_article_needed':
            groups.setdefault(f.law_name, []).append(f)
    for law_name, group in groups.items():
        units = [f.law_unit for f in group]
        out.append(Finding(
            branch='C', reg_id='', article_key='', hang=0, verdict='new_article_needed',
            relation_type='wording', law_name=law_name,
            law_unit=f'{units[0]} 외 {len(units) - 1}곳' if len(units) > 1 else units[0],
            confidence=0.7, link_method='semantic', due_date=group[0].due_date,
            evidence_law=[e for f in group[:3] for e in f.evidence_law][:3],
            rationale=(f'새 법령 {law_name}이 기관에 의무를 지우는 조문 {len(units)}개 '
                       f'({", ".join(units[:6])}{" 등" if len(units) > 6 else ""})에 대해 '
                       f'대응하는 KIC 내규 조문이 없다. **내규 신설이 필요하다.**'),
            draft_text='신설이 필요한 의무 조문:\n' + '\n'.join(f'  - {u}' for u in units)))
    return sorted(out, key=lambda f: (f.verdict != 'new_article_needed', f.law_name))


def run_day(day: str, topk: int = 3, verbose: bool = True,
            group: bool = True) -> tuple[list[Stage1Result], list[Finding]]:
    results = stage1(day, verbose)
    known = known_law_ids(day)
    findings: list[Finding] = []
    for result in results:
        if not result.passed:
            continue
        if result.law_id in known:
            if verbose:
                config.say(f'  [갈래 A로] {result.law_name} — 이미 연결 DB에 있는 법령이다')
            continue
        findings += stage2(result, day, topk, verbose)
    return results, aggregate(findings) if group else findings


def _iso(yyyymmdd: str) -> str:
    s = (yyyymmdd or '').replace('-', '')
    return f'{s[:4]}-{s[4:6]}-{s[6:8]}' if len(s) == 8 else ''


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2:
        sys.exit('사용: python -m kic_agent.branches.c_new_law <YYYY-MM-DD>')
    day = sys.argv[1]
    results, findings = run_day(day)
    config.say('\n── 1단계 상위 12건 ──')
    for r in results[:12]:
        config.say('  ' + r.line())
    config.say(f'\n── 2단계 판정 {len(findings)}건 ──')
    for f in findings:
        head = f'{f.reg_id} {f.article_key}' if f.reg_id else '(신설)'
        config.say(f'  [{f.verdict}] {head} <- {f.law_name} {f.law_unit}')
        config.say(f'      {f.rationale[:160]}')
