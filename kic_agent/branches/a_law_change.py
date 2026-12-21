"""갈래 A — 연결된 법령이 바뀌었을 때 영향받는 KIC 조문을 찾아 판정한다 (계획서 §4.8).

목적: 법령 변경 하나하나에 대해 '수정 필요 / 영향 없음 / 확인 필요'를 내고 근거를 남긴다.
사용: `from kic_agent.branches.a_law_change import analyze`
      `analyze(conn, law_change, as_of='2024-07-02')` -> [Finding]
입력: detect.changes.LawChange, 연결 DB(links), 그 시점 KIC 조문(reg_units)
출력: Finding 목록 (findings 표에 그대로 들어간다)

**M0 판정은 규칙만 쓴다. LLM은 쓰지 않는다** (계획서 §4.13 M0 완료 기준).
  1 변경 성격: 자구 정비뿐이면(정비 사전 + 규범 요소 수치가 그대로) -> no_impact
  2 참조형(direct_ref): **참조한 항·호가 실제로 바뀌었는지만** 본다. 다른 호만 바뀌었으면 no_impact
    (G6: 이해충돌 세칙 제3조는 법 제2조제6호를 참조하는데 바뀐 곳은 제3호)
  3 문구 차용·준용(wording/benchmark): 그 시점 KIC 문구의 규범 요소를 새 법령과 비교.
    어긋나면 needs_change, 같으면 no_impact (G1: 5세/24개월 -> 8세/36개월)
  4 수치 연동(numeric): 별표 숫자 비교가 필요하다. B7 전까지는 needs_review

연결당 판정(1~4) 외에 **연결 없이 도는 검사 두 개**가 더 있다.
  `_term_drift`  이번 개정이 용어를 일괄 치환했는지 (G3, B17/#023). 수치가 아니라 말이
                 바뀌는 경우라 1~4로는 안 잡힌다. 검사는 `link/terms.py` 공용 모듈.
  `_indirect`    위임 사슬로만 닿는 간접 영향 (#018). needs_review 로만 낸다.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field

from .. import config
from ..detect.changes import LawChange, UnitChange
from ..link import norms
from ..parse import annex
from ..parse.regulation_pdf import parse

NORM_MATCH_MIN = 0.99      # 규범 요소가 이 점수 이상이면 '이미 맞춰져 있다'로 본다
TERM_DRIFT_MIN_UNITS = 3   # 용어 일괄 치환으로 보려면 바뀐 단위가 최소 이만큼 (B17)

# 관계 유형의 사람 말 이름. **여기가 유일한 출처다** — `brief.RELATION_LABEL` 이 이것을 쓴다.
RELATION_KO = {
    'direct_ref': '직접 인용·위임', 'wording': '문구 차용',
    'benchmark': '준용·참고', 'numeric': '수치 연동',
}


def _reg_name(reg_id: str) -> str:
    """내규 id -> 사람이 읽는 이름. 등록되지 않은 것은 id 를 그대로 보여 준다(B16)."""
    return config.REGULATIONS.get(reg_id, {}).get('name', reg_id)


@dataclass
class PathNode:
    """근거 경로의 마디 하나 (#035).

    '왜 이 조문이 영향을 받나'를 **글이 아니라 사슬**로 보여 주기 위한 것이다. #017이 이것을
    '비용 대비 효과 1위'로 꼽았다 — 준법감시 담당자가 가장 먼저 묻는 것이 경로이기 때문이다.
    """
    label: str          # '한국투자공사법 제12조' · '위탁자산 평가세칙 제8조'
    kind: str           # 'law_changed'(바뀐 조문) | 'law'(거쳐 가는 법령) | 'reg'(KIC 내규)
    via: str = ''       # **이 마디로 오게 된 관계.** 첫 마디는 비어 있다


@dataclass
class Finding:
    """영향 판정 하나. findings 표의 한 줄."""
    branch: str
    reg_id: str
    article_key: str
    hang: int
    verdict: str               # needs_change | no_impact | needs_review
    relation_type: str
    law_name: str
    law_unit: str              # '제20조 제5항'
    rationale: str
    evidence_law: list[str] = field(default_factory=list)
    evidence_reg: list[str] = field(default_factory=list)
    due_date: str = ''         # 시행일
    confidence: float = 0.0
    link_method: str = ''
    draft_text: str = ''
    # 근거가 **원문 인용이 아니라 요약**인가 (verify.py 가 건너뛴다).
    # 별표 수치 연동(G7)이 그렇다 — 법령 별표 본문은 셀 중첩 리스트고, 사람에게 보여 줄 근거는
    # '별표 32 고정급적 연봉제…' 같은 이름과 뽑아낸 금액이다. 그 금액은 `parse/annex.py` 가
    # 원문에서 추출한 것이고 12개 버전 전부 원문 대조로 확인했다(#014).
    evidence_synth: bool = False
    # 판정이 **어느 KIC 버전 문구를 보고** 내린 것인가 ('YYYY-MM').
    # 검증(verify.py)이 날짜로 버전을 다시 찾으면 어긋난다 — 휴가세칙 2021-02판의 실제 개정일은
    # **2021-01-28**(월 경계, #020)이라 날짜로 찾으면 직전 판을 집어 '원문에 없다'가 된다(#031).
    reg_version: str = ''
    # 근거 경로 (#035). **위임 사슬처럼 중간 마디가 있을 때만** 채운다 — 직접 인용은
    # [법령 조문] → [KIC 조문] 두 마디뿐이라 `brief.path_of()` 가 필드에서 만들어 낸다.
    path: list[PathNode] = field(default_factory=list)

    def key(self) -> str:
        """**재생해도 변하지 않는 식별자** (#042).

        사람의 결정(코멘트·검토 완료)을 `finding_id` 에 매달면 안 된다 — 재생할 때마다 그날
        판정을 지우고 다시 넣으므로(#040 `_clear_day`) id 가 통째로 바뀐다. 결정이 전부
        끊어진다. 그래서 **내용으로 만든 키**를 쓴다.

        날짜를 넣지 않는 것이 중요하다: 같은 지적을 다른 날 다시 만나도 **같은 건**이다.
        """
        import hashlib
        raw = '|'.join((self.branch, self.reg_id or '', self.article_key or '',
                        str(self.hang or 0), self.law_name or '', self.law_unit or '',
                        self.relation_type or ''))
        return hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16]

    def as_row(self) -> dict:
        return {'branch': self.branch, 'reg_id': self.reg_id, 'article_key': self.article_key,
                'hang': self.hang, 'verdict': self.verdict, 'relation_type': self.relation_type,
                'rationale': self.rationale, 'due_date': self.due_date,
                'confidence': self.confidence}


def reg_text_as_of(conn: sqlite3.Connection, reg_id: str, article_key: str, as_of: str) -> tuple[str, str]:
    """그 날짜에 효력이 있던 KIC 조문 문구 -> (version_date, 조문 전체 본문).

    항으로 나뉘어 있어도 한 조문 안의 항을 모두 이어 붙여 돌려준다 — 준용 관계는 조문 단위로 맞춘다.
    """
    row = conn.execute(
        'SELECT version_date FROM reg_versions WHERE reg_id = ? AND version_date <= ? '
        'ORDER BY version_date DESC LIMIT 1', (reg_id, as_of[:7])).fetchone()
    if row is None:
        return '', ''
    version = row['version_date']
    parts = conn.execute(
        'SELECT text FROM reg_units WHERE reg_id = ? AND version_date = ? AND article_key = ? '
        'ORDER BY hang', (reg_id, version, article_key)).fetchall()
    return version, ''.join(p['text'] for p in parts)


def links_for_law(conn: sqlite3.Connection, law_id: str) -> list[sqlite3.Row]:
    """그 법령에 걸린 연결 전부 (조문 지정 있는 것과 없는 것 모두)."""
    return conn.execute('SELECT * FROM links WHERE law_id = ? AND status != ?',
                        (law_id, 'rejected')).fetchall()


def _relevant(link: sqlite3.Row, units: list[UnitChange]) -> list[UnitChange]:
    """연결이 가리키는 범위 안에서 실제로 바뀐 단위만 추린다.

    연결이 조·항·호를 어디까지 지정했느냐에 따라 보는 범위가 다르다.
      제2조제6호 지정 -> 그 호가 바뀌어야 영향 (G6: 바뀐 곳이 제3호면 걸리지 않는다)
      제26조만 지정   -> 그 조문의 어느 항이든
      지정 없음(법 전체) -> 그 법령의 어느 조문이든
    """
    out = []
    for u in units:
        jo, jo_branch, hang, ho = u.key
        if link['jo'] is not None:
            if jo != link['jo'] or jo_branch != (link['jo_branch'] or 0):
                continue
            if link['hang_law'] is not None and hang != link['hang_law']:
                continue
            if link['ho_law'] is not None and ho != link['ho_law']:
                continue
        out.append(u)
    return out


def _unit_label(jo, jo_branch, hang, ho) -> str:
    s = f'제{jo}조' + (f'의{jo_branch}' if jo_branch else '')
    if hang:
        s += f' 제{hang}항'
    if ho:
        s += f' 제{ho}호'
    return s


def analyze(conn: sqlite3.Connection, change: LawChange, as_of: str) -> list[Finding]:
    """법령 변경 하나 -> Finding 목록. `as_of` 는 감지 날짜(재생에서는 그 날).

    **연결 하나당 판정 하나.** 바뀐 단위마다 발사하면 안 된다 — 한국투자공사법 2020-06-09
    타법개정(66개 단위 변경)에서 조문 지정 없는 연결 9개가 단위마다 걸려 598건이 나왔다(#013).
    연결이 가리키는 범위 안에서 바뀐 단위를 모아 한 번만 판정한다.
    """
    out: list[Finding] = []
    seen: set[tuple] = set()
    for link in links_for_law(conn, change.law_id):
        key = (link['reg_id'], link['article_key'], link['hang'] or 0,
               link['jo'], link['jo_branch'], link['hang_law'], link['ho_law'],
               link['law_annex_no'])
        if key in seen:
            continue
        if link['law_annex_no']:
            finding = _judge_annex(conn, change, link, as_of)
            if finding:
                seen.add(key)
                out.append(finding)
            continue
        touched = _relevant(link, change.units)
        if not touched:
            finding = _untouched(change, link, as_of)
            if finding:
                seen.add(key)
                out.append(finding)
            continue
        seen.add(key)
        finding = _judge(conn, change, touched, link, as_of)
        if finding:
            out.append(finding)
    out += _term_drift(conn, change, as_of)
    out += _indirect(conn, change, as_of, {(f.reg_id, f.article_key) for f in out})
    return out


def _term_drift(conn, change: LawChange, as_of: str) -> list[Finding]:
    """이번 개정이 **용어를 일괄 치환**했는지 보고, 아직 옛 표현인 KIC 조문을 찾는다 (G3, B17).

    **연결당 판정으로는 못 잡는다.** `_judge` 의 wording·benchmark 분기는 규범 요소(수치)만
    비교하는데(`quantities_only=True`), 보안세칙·보안업무규정에는 숫자가 없다. 그래서 G3가
    `no_impact`("규범 요소가 이미 같다")나 `needs_review`("비교할 수치를 못 뽑았다")로 빠졌다
    (#023). 용어 치환은 **수치가 아니라 말**이 바뀌는 것이라 다른 검사가 필요하다.

    **연결이 없는 조문도 봐야 한다.** 일괄 치환은 여러 조문에 걸치고, 보안세칙 제15~20조에는
    연결이 없다(#015에서 규칙 판정기가 `none`으로 버렸다). 그래서 연결 목록이 아니라
    **그 규정의 모든 조문**을 글자로 훑는다 — 검사 자체는 `link/terms.py` 가 한다.

    갈래 B와 다른 점: 갈래 B는 내규 버전 시점에서 `months` 전 법령과 견주지만, 여기는
    **`change.old` vs `change.new`** 라는 정확한 쌍이 이미 있다. 되짚을 창이 필요 없다.

    그 시점 내규 버전이 없으면 `needs_review` 로 남긴다 — '비교할 수 없었다'를
    '영향 없음'으로 말하지 않는다(#014의 G7 2016년과 같은 원칙).
    """
    from ..link import semantic, terms
    if change.old is None:
        return []                      # 제정은 갈래 C 소관
    # ① 싼 관문부터. 바뀐 단위를 글자 n-gram으로만 훑어 '일괄 치환 흔적'이 없으면 끝낸다.
    #    이것 없이 바로 전문을 Kiwi로 분석하면 재생이 10분을 넘긴다(자본시장법 시행령 96버전).
    pairs = [(u.old.body, u.new.body) for u in change.units
             if u.kind == 'modified' and u.old and u.new and not u.tidy_only]
    if len(pairs) < TERM_DRIFT_MIN_UNITS or not terms.replacement_signal(pairs):
        return []
    reg_ids = [r['reg_id'] for r in conn.execute(
        'SELECT DISTINCT reg_id FROM links WHERE law_id = ? AND status != ? '
        "AND target_kind = 'law'", (change.law_id, 'rejected'))]
    if not reg_ids:
        return []
    # ② 용어는 **바뀐 단위만** Kiwi로 찾는다. 전문에 Kiwi를 돌리면 자본시장법 시행령
    #    (101버전 × 2.8MB)에서 재생이 끝나지 않는다. 앵커는 전문을 str.count 로 본다.
    old_changed = ' '.join(o for o, _ in pairs)
    new_changed = ' '.join(n for _, n in pairs)
    old_full = ' '.join(u.body for u in change.old.units)
    drifted = terms.drifted_terms(old_changed, new_changed, min_count=3)
    if not drifted:
        return []
    out: list[Finding] = []
    for reg_id in sorted(reg_ids):
        version = _reg_version_as_of(conn, reg_id, as_of)
        if version is None:
            out.append(Finding(
                branch='A', reg_id=reg_id, article_key='', hang=0,
                verdict='needs_review', relation_type='wording',
                law_name=change.law_name, law_unit=f'용어 "{drifted[0]}"',
                confidence=0.3, link_method='term_drift',
                due_date=_iso(change.effective),
                rationale=(f'{change.law_name}이 이번 개정에서 **"{drifted[0]}"** 등으로 '
                           f'용어를 일괄 치환했다. 그런데 {as_of} 시점의 '
                           f'{config.REGULATIONS[reg_id]["name"]} 버전을 받아 두지 않아 '
                           f'어긋나는지 확인할 수 없다 — 사람이 봐야 한다.')))
            continue
        pool = semantic.reg_units(reg_id, version, strict=True)
        for term, anchor, new_arts, old_arts in terms.find_drift_cheap(
                pairs, old_full, pool):
            carrier = next((u for u in change.new.units
                            if term in terms.nospace(u.body)), None)
            partial = bool(new_arts)
            out.append(Finding(
                branch='A', reg_id=reg_id, article_key=', '.join(old_arts[:8]), hang=0,
                reg_version=version,
                verdict='needs_change', relation_type='wording',
                law_name=change.law_name,
                law_unit=f'용어 "{term}"' + (f' ({carrier.label})' if carrier else ''),
                confidence=0.7 if partial else 0.6, link_method='term_drift',
                due_date=_iso(change.effective),
                evidence_law=[carrier.text[:400]] if carrier else [],
                evidence_reg=[next(u.text[:400] for u in pool
                                   if anchor in terms.nospace(u.text))],
                rationale=(
                    f'{change.law_name} 이번 개정(시행 {change.effective})이 '
                    f'**"{term}"**로 용어를 일괄 치환했다. '
                    + (f'{config.REGULATIONS[reg_id]["name"]} {version}판은 '
                       f'{", ".join(new_arts)}에서만 새 용어를 쓰고 나머지 '
                       f'{len(old_arts)}개 조문은 아직 **"{anchor}"** 표현이다'
                       if partial else
                       f'{config.REGULATIONS[reg_id]["name"]} {version}판은 '
                       f'{len(old_arts)}개 조문이 모두 **"{anchor}"** 표현에 머물러 있다')
                    + f' ({", ".join(old_arts[:8])}'
                      f'{" 등" if len(old_arts) > 8 else ""}). 용어 일괄 반영이 필요하다.'),
                draft_text=f'법령(시행 {change.effective}): '
                           f'{(carrier.body if carrier else "")[:250]}'))
    return out


def _reg_version_as_of(conn, reg_id: str, as_of: str) -> str | None:
    """그 날짜에 효력이 있던 내규 버전. 없으면 None — **가장 이른 버전으로 되돌아가지 않는다.**

    되돌아가면 재생 누수다. 2021-05-18 재생에서 2022-05 제정 세칙을 답으로 쓰던 버그와
    같은 종류다(#016).
    """
    row = conn.execute(
        'SELECT version_date FROM reg_versions WHERE reg_id = ? AND version_date <= ? '
        'ORDER BY version_date DESC LIMIT 1', (reg_id, as_of[:7])).fetchone()
    return row['version_date'] if row else None


def _indirect(conn, change: LawChange, as_of: str, already: set) -> list[Finding]:
    """위임 사슬을 거쳐 간접으로 영향받는 KIC 조문 (계획서 §4.4 경로 ②, #018).

    바뀐 것이 **하위 법령**이고 KIC 내규는 그 **모법 조문**만 인용한 경우를 잡는다.
    예: 위탁자산 평가세칙 제8조은 한국투자공사법 제12조를 인용하는데, 그 조문이 위임한
        시행령 제4·5·8조에는 직접 연결이 없다. 시행령만 바뀌면 직접 연결로는 안 잡힌다.
    직접 인용이 아니므로 판정은 `needs_review` 로만 낸다 — 경로가 맞는지 사람이 봐야 한다.
    """
    from ..link import delegation
    out: list[Finding] = []
    seen: set[tuple] = set()
    for unit in change.units:
        if unit.tidy_only:
            continue
        for hit in delegation.affected_kic(conn, change.law_id, unit.key[0]):
            key = (hit['reg_id'], hit['article_key'])
            if key in already or key in seen:
                continue
            seen.add(key)
            reg_label = f'{_reg_name(hit["reg_id"])} {hit["article_key"]}'.strip()
            # 경로: [바뀐 하위 조문] → (위임) → [거쳐 가는 모법 조문들] → (관계) → [KIC 조문].
            # `route` 의 **마지막 홉이 곧 via 노드**라 따로 덧붙이지 않는다 — 덧붙이면 같은
            # 조문이 두 번 나온다(#035에서 이유 문장이 실제로 그랬다).
            nodes = [PathNode(f'{change.law_name} {unit.label}', 'law_changed')]
            for h in hit.get('route', []):
                nodes.append(PathNode(f'{h["law_name"]} 제{h["jo"]}조', 'law',
                                      via=f'위임({h["via_kind"]})'))
            nodes.append(PathNode(reg_label, 'reg',
                                  via=RELATION_KO.get(hit['relation_type'],
                                                      hit['relation_type'])))
            out.append(Finding(
                branch='A', reg_id=hit['reg_id'], article_key=hit['article_key'],
                hang=hit['hang'] or 0, verdict='needs_review',
                relation_type=hit['relation_type'], law_name=change.law_name,
                law_unit=unit.label, confidence=0.4, link_method='delegation',
                due_date=_iso(change.effective),
                evidence_law=[unit.new.text] if unit.new else [],
                path=nodes,
                rationale=(f'{change.law_name} {norms.josa(unit.label, "이가")} 바뀌었습니다. '
                           f'{reg_label}는 이 조문을 직접 인용하지 않지만, **다른 법령의 위임 '
                           f'관계를 통해 간접적으로 연결됩니다** — '
                           f'{" → ".join(n.label for n in nodes)}. '
                           f'연결이 맞는지 담당자가 확인해야 합니다.')))
    return out


def _judge_annex(conn, change: LawChange, link: sqlite3.Row, as_of: str) -> Finding | None:
    """별표를 가리키는 연결 (수치 연동, G7). 법령 별표의 금액과 KIC 별표의 금액을 맞댄다.

    맞댈 항목은 `links.item_map`({"사장": "차관"})이 정한다. 근거는 임원보수규정 별표1 주석
    "※사장은 매년 정무직공무원(차관) 연봉과 연계하여 조정"(#002).
    """
    hit = next((a for a in change.annexes if a.no == link['law_annex_no']), None)
    if hit is None:
        return None
    items = json.loads(link['item_map']) if link['item_map'] else {}
    if not items:
        return Finding(
            branch='A', reg_id=link['reg_id'], article_key=link['article_key'],
            hang=0, verdict='needs_review', relation_type=link['relation_type'],
            law_name=link['law_name'], law_unit=hit.label, confidence=0.4,
            link_method=link['method'], due_date=_iso(change.effective),
            rationale=f'{link["law_name"]} {norms.josa(hit.label, "이가")} 바뀌었다. '
                      f'맞댈 항목이 정해져 있지 않아 '
                      f'사람이 확인해야 한다.')

    old_law, new_law = hit.amounts()
    version, reg_items = _reg_annex_as_of(conn, link['reg_id'], link['article_key'], as_of)
    lines, drafts, changed, missing = [], [], False, False
    for reg_item, law_item in items.items():
        law_old = annex.find_amount(old_law, law_item)
        law_new = annex.find_amount(new_law, law_item)
        reg_now = annex.find_amount(reg_items, reg_item)
        if law_new is None or reg_now is None:
            # 한쪽 금액을 못 찾으면 '영향 없음'이 아니다 — 실제 차이를 가릴 수 있다.
            missing = True
            side = 'KIC' if reg_now is None else '법령'
            lines.append(f'{reg_item} ↔ {law_item}: {side} 쪽 금액을 못 찾았다'
                         + (f' ({as_of} 시점에 받아 둔 {link["reg_id"]} 버전이 없다)'
                            if reg_now is None and not version else ''))
            continue
        if law_old and law_new != law_old:
            rate = law_new / law_old - 1
            target = round(reg_now * (1 + rate))
            changed = True
            lines.append(f'{law_item} {law_old:,} → {law_new:,} 천원 ({rate * 100:+.2f}%), '
                         f'KIC {reg_item}은 {version}판 기준 {reg_now:,} 천원')
            drafts.append(f'  - {reg_item}: {reg_now:,} → 약 {target:,} 천원 '
                          f'({law_item} 인상률 {rate * 100:+.2f}% 적용)')
        else:
            lines.append(f'{law_item} {law_new:,} 천원 그대로')

    common = dict(branch='A', reg_id=link['reg_id'], article_key=link['article_key'], hang=0,
                  relation_type=link['relation_type'], law_name=link['law_name'],
                  reg_version=version,
                  law_unit=hit.label, link_method=link['method'],
                  due_date=_iso(change.effective),
                  evidence_law=[f'{hit.label} {hit.title}'],
                  evidence_reg=[f'{link["article_key"]} ({version}판): '
                                + ', '.join(f'{k} {v:,}' for k, v in reg_items.items())],
                  # 위 두 근거는 원문 인용이 아니라 뽑아낸 금액의 요약이다 (Finding.evidence_synth 주석)
                  evidence_synth=True)
    if missing:
        return Finding(verdict='needs_review', confidence=0.3,
                       rationale=f'{link["law_name"]} {norms.josa(hit.label, "이가")} 바뀌었는데 맞대 볼 금액을 '
                                 f'못 찾았다. ' + ' / '.join(lines), **common)
    if not changed:
        return Finding(verdict='no_impact', confidence=0.8,
                       rationale=f'{link["law_name"]} {hit.label}는 바뀌었지만 맞대는 항목 금액은 '
                                 f'그대로다. ' + ' / '.join(lines), **common)
    return Finding(
        verdict='needs_change', confidence=0.85,
        rationale=f'{link["law_name"]} {hit.label}의 연동 금액이 바뀌었다. ' + ' / '.join(lines),
        draft_text=(f'[{link["reg_id"]} {link["article_key"]}] {hit.label} 개정 반영 (초안)\n'
                    f'바꿀 값:\n' + '\n'.join(drafts)), **common)


def _reg_annex_as_of(conn, reg_id: str, article_key: str, as_of: str) -> tuple[str, dict]:
    """그 날짜에 효력이 있던 KIC 별표의 {항목: 금액}. PDF를 다시 읽는다."""
    row = conn.execute(
        'SELECT version_date, file FROM reg_versions WHERE reg_id = ? AND version_date <= ? '
        'ORDER BY version_date DESC LIMIT 1', (reg_id, as_of[:7])).fetchone()
    if row is None:
        return '', {}
    parsed = parse(config.DATA / reg_id / row['file'])
    return row['version_date'], annex.reg_amounts(parsed['annex_lines'], article_key)


def _untouched(change: LawChange, link: sqlite3.Row, as_of: str) -> Finding | None:
    """참조한 조문은 바뀌었지만 **참조한 항·호는 그대로**인 경우 -> 영향 없음을 근거와 함께 남긴다.

    G6이 이것이다. 이해충돌 세칙 제3조는 법 제2조제6호를 참조하는데 2026-03-24 개정이 바꾼 곳은
    제2조제3호(고위공직자 목록)다. 브리핑의 '영향 없음(근거)' 칸(계획서 §4.12)에 쓴다.
    조문 지정이 아예 없는 연결은 비교할 대상이 없어 아무것도 남기지 않는다.
    """
    if link['jo'] is None or (link['hang_law'] is None and link['ho_law'] is None):
        return None
    same_article = [u for u in change.units
                    if u.key[0] == link['jo'] and u.key[1] == (link['jo_branch'] or 0)]
    if not same_article:
        return None
    ref = _unit_label(link['jo'], link['jo_branch'] or 0, link['hang_law'], link['ho_law'])
    changed = ', '.join(sorted({_unit_label(*u.key) for u in same_article})[:5])
    return Finding(
        branch='A', reg_id=link['reg_id'], article_key=link['article_key'],
        hang=link['hang'] or 0, verdict='no_impact', relation_type=link['relation_type'],
        law_name=link['law_name'], law_unit=ref, confidence=0.9, link_method=link['method'],
        due_date=_iso(change.effective),
        evidence_law=[u.new.text for u in same_article if u.new][:3],
        rationale=(f'KIC {norms.josa(link["article_key"], "이가")} 참조하는 '
                   f'{link["law_name"]} {norms.josa(ref, "은는")} 그대로다. '
                   f'이번에 바뀐 곳은 {changed}이다. 영향 없음.'))


def _judge(conn, change: LawChange, touched: list[UnitChange], link: sqlite3.Row,
           as_of: str) -> Finding | None:
    relation = link['relation_type']
    # 대표 단위: 자구 정비가 아닌 것 중 첫째. 전부 자구 정비면 첫째.
    substantive = [u for u in touched if not u.tidy_only]
    unit = (substantive or touched)[0]
    law_label = _unit_label(*unit.key)
    if len(touched) > 1:
        law_label += f' 외 {len(touched) - 1}곳'
    version, reg_text = reg_text_as_of(conn, link['reg_id'], link['article_key'], as_of)
    common = dict(branch='A', reg_id=link['reg_id'], article_key=link['article_key'],
                  hang=link['hang'] or 0, relation_type=relation, law_name=link['law_name'],
                  reg_version=version,
                  law_unit=law_label, due_date=_iso(change.effective),
                  link_method=link['method'],
                  evidence_law=[t for t in (unit.old.text if unit.old else '',
                                            unit.new.text if unit.new else '') if t],
                  evidence_reg=[reg_text] if reg_text else [])

    # 1. 걸린 변경이 모두 자구 정비·인용 주소 정비뿐이면 영향 없음 (G5, B18)
    if not substantive:
        kinds = sorted({u.tidy_kind for u in touched if u.tidy_kind})
        why = '·'.join(kinds) if kinds else '자구 정비'
        extra = (' 인용 주소가 더 구체화됐을 뿐 가리키는 내용은 그대로다.'
                 if '인용 주소 정비' in kinds else '')
        return Finding(verdict='no_impact', confidence=0.9,
                       rationale=f'{link["law_name"]} {law_label} 변경이 {why}뿐이다'
                                 f'(규범 요소 수치가 그대로).{extra} '
                                 f'KIC {link["article_key"]}에 영향 없음.',
                       **common)

    # 2. 참조형: 참조한 단위가 바뀌었으면 수정 필요 (G6은 여기 오기 전 _relevant 에서 걸러진다)
    if relation == 'direct_ref':
        if link['jo'] is None:
            return Finding(verdict='needs_review', confidence=0.4,
                           rationale=f'{norms.josa(link["article_key"], "이가")} '
                                     f'{norms.josa(link["law_name"])} 조문 지정 없이 '
                                     f'인용한다. 그 법령에서 {len(substantive)}곳이 실질 변경됐으니 '
                                     f'사람이 범위를 확인해야 한다.', **common)
        if link['hang_law'] is None and link['ho_law'] is None:
            return Finding(verdict='needs_review', confidence=0.5,
                           rationale=f'{norms.josa(link["article_key"], "이가")} 참조하는 {link["law_name"]} '
                                     f'제{link["jo"]}조에서 {len(substantive)}곳이 실질 변경됐다. '
                                     f'참조가 가리키는 내용이 달라졌는지 사람이 봐야 한다.', **common)
        return Finding(verdict='needs_change', confidence=0.8,
                       rationale=f'{norms.josa(link["article_key"], "이가")} 참조하는 {law_label}의 '
                                 f'문구가 바뀌었다. '
                                 f'참조가 가리키는 내용이 달라졌는지 확인하고 반영해야 한다.',
                       **common)

    # 3. 문구 차용·준용: 그 시점 KIC 문구와 새 법령의 규범 요소 비교 (G1·G2·G3)
    if relation in ('wording', 'benchmark'):
        if not reg_text:
            return Finding(verdict='needs_review', confidence=0.3,
                           rationale=f'{as_of} 시점의 KIC {link["article_key"]} 문구를 찾지 못했다.',
                           **common)
        new_body = unit.new.body if unit.new else ''
        diff = norms.compare(reg_text, new_body, quantities_only=True)
        if diff.score >= NORM_MATCH_MIN:
            return Finding(verdict='no_impact', confidence=0.8,
                           rationale=f'KIC {link["article_key"]}({version}판)의 규범 요소가 '
                                     f'바뀐 {norms.josa(law_label, "과와")} 이미 같다.', **common)
        if not diff.only_a and not diff.only_b:
            return Finding(verdict='needs_review', confidence=0.3,
                           rationale=f'양쪽에서 비교할 규범 요소(수치)를 못 뽑았다. '
                                     f'{law_label} 변경의 영향을 사람이 봐야 한다.', **common)
        if not diff.only_b:
            # 법령 쪽 기준이 모두 KIC에 이미 있다. KIC가 더 많은 내용을 담고 있을 뿐이므로
            # 수정 필요로 올리지 않는다 — 헛경보를 줄이는 쪽이 중요하다(계획서 §7 정밀도).
            return Finding(verdict='needs_review', confidence=0.4,
                           rationale=(f'{law_label}의 기준은 KIC {link["article_key"]}'
                                      f'({version}판)에 이미 들어 있다. KIC에만 있는 것: '
                                      f'{sorted(diff.only_a)}. 문구 변경의 영향을 사람이 봐야 한다.'),
                           **common)
        return Finding(
            verdict='needs_change', confidence=0.85,
            rationale=(f'{norms.josa(law_label, "이가")} 바뀌어 '
                       f'KIC {link["article_key"]}({version}판)와 기준이 '
                       f'어긋난다. 법령에만 있는 것: {sorted(diff.only_b)} / '
                       f'KIC에만 있는 것: {sorted(diff.only_a)}'),
            draft_text=_draft(link, law_label, reg_text, new_body, diff), **common)

    # 4. 수치 연동(별표): B7 전까지는 사람 확인
    if relation == 'numeric':
        return Finding(verdict='needs_review', confidence=0.4,
                       rationale=f'{law_label} 수치가 바뀌었다. 별표 표 셀 단위 비교(B7)가 '
                                 f'있어야 자동 판정할 수 있다.', **common)
    return None


def _draft(link, law_label: str, reg_text: str, law_text: str, diff) -> str:
    return review_draft(reg_text, law_text, law_label)


def review_draft(reg_text: str, law_text: str, law_label: str) -> str:
    """단위가 같아도 서로 다른 의무의 수치를 치환하지 않는다."""
    import re
    if '육아시간' in reg_text and '육아시간' in law_text:
        def term(text):
            matches = re.findall(r'(\d+)\s*개월', text)
            return matches[0] if len(matches) == 1 else None

        old, new = term(reg_text), term(law_text)
        if old and new and old != new:
            return (f'{law_label} · 육아시간 사용 기간 {old}개월 → {new}개월\n'
                    f'기간 외에 연령·학년 조건도 별도로 검토하세요.\n'
                    f'현행 내규\n{reg_text}\n법령 근거\n{law_text}')
    if ('모성보호시간' in reg_text and '모성보호시간' in law_text
            and '승인' in law_text and '승인' not in reg_text
            and re.search(r'12주\s*이내\s*또는\s*32주\s*이후', law_text)
            and '승인해야 한다' in law_text):
        clause = next((s.strip() for s in re.split(r'(?=[①-⑳])', reg_text)
                       if '모성보호시간' in s and '검진휴가' not in s), '')
        if clause.startswith('②') and clause.endswith('다.'):
            return (f'{law_label} · 준용 범위와 승인 의무 적용 여부 확인 후 채택\n'
                    f'현행\n{clause}\n개정안\n{clause} 다만, 임신 후 12주 이내 또는 '
                    '32주 이후에 있는 여직원이 모성보호시간의 사용을 신청하면 이를 승인하여야 한다.\n'
                    '제1항의 검진 주기는 변경 대상에서 제외합니다.')
    return (f'{law_label} · 적용 대상과 조건을 대조한 후 문안을 작성하세요.\n'
            f'현행 내규\n{reg_text}\n법령 근거\n{law_text}')



def _iso(yyyymmdd: str) -> str:
    s = (yyyymmdd or '').replace('-', '')
    return f'{s[:4]}-{s[4:6]}-{s[6:8]}' if len(s) == 8 else ''
