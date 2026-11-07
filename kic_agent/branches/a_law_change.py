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
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field

from ..detect.changes import LawChange, UnitChange
from ..link import norms

NORM_MATCH_MIN = 0.99      # 규범 요소가 이 점수 이상이면 '이미 맞춰져 있다'로 본다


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
               link['jo'], link['jo_branch'], link['hang_law'], link['ho_law'])
        if key in seen:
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
    return out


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
        rationale=(f'KIC {link["article_key"]}가 참조하는 {link["law_name"]} {ref}는 그대로다. '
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
                  law_unit=law_label, due_date=_iso(change.effective),
                  link_method=link['method'],
                  evidence_law=[t for t in (unit.old.text if unit.old else '',
                                            unit.new.text if unit.new else '') if t],
                  evidence_reg=[reg_text] if reg_text else [])

    # 1. 걸린 변경이 모두 자구 정비뿐이면 영향 없음 (G5)
    if not substantive:
        return Finding(verdict='no_impact', confidence=0.9,
                       rationale=f'{link["law_name"]} {law_label} 변경이 자구 정비뿐이다'
                                 f'(규범 요소 수치가 그대로). KIC {link["article_key"]}에 영향 없음.',
                       **common)

    # 2. 참조형: 참조한 단위가 바뀌었으면 수정 필요 (G6은 여기 오기 전 _relevant 에서 걸러진다)
    if relation == 'direct_ref':
        if link['jo'] is None:
            return Finding(verdict='needs_review', confidence=0.4,
                           rationale=f'{link["article_key"]}가 {link["law_name"]}를 조문 지정 없이 '
                                     f'인용한다. 그 법령에서 {len(substantive)}곳이 실질 변경됐으니 '
                                     f'사람이 범위를 확인해야 한다.', **common)
        if link['hang_law'] is None and link['ho_law'] is None:
            return Finding(verdict='needs_review', confidence=0.5,
                           rationale=f'{link["article_key"]}가 참조하는 {link["law_name"]} '
                                     f'제{link["jo"]}조에서 {len(substantive)}곳이 실질 변경됐다. '
                                     f'참조가 가리키는 내용이 달라졌는지 사람이 봐야 한다.', **common)
        return Finding(verdict='needs_change', confidence=0.8,
                       rationale=f'{link["article_key"]}가 참조하는 {law_label}의 문구가 바뀌었다. '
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
                                     f'바뀐 {law_label}와 이미 같다.', **common)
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
            rationale=(f'{law_label}가 바뀌어 KIC {link["article_key"]}({version}판)와 기준이 '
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
    """수정안 초안 (규칙판). 신구 대조 형식으로, 바꿀 값만 짚어 준다.

    M0에서는 LLM을 쓰지 않으므로 문장을 새로 쓰지 않고 '무엇을 무엇으로' 만 적는다.
    """
    pairs = []
    for b in sorted(diff.only_b):
        kind = b.split(':', 1)[0]
        was = [a.split(':', 1)[1] for a in sorted(diff.only_a) if a.startswith(kind + ':')]
        pairs.append(f'  - {kind}: ' + (f'{", ".join(was)} → ' if was else '신설 → ')
                     + b.split(':', 1)[1])
    return (f'[{link["reg_id"]} {link["article_key"]}] {law_label} 개정 반영 (초안)\n'
            f'바꿀 값:\n' + '\n'.join(pairs)
            + f'\n\n현행(KIC): {reg_text[:300]}'
              f'\n개정(법령): {law_text[:300]}')


def _iso(yyyymmdd: str) -> str:
    s = (yyyymmdd or '').replace('-', '')
    return f'{s[:4]}-{s[4:6]}-{s[6:8]}' if len(s) == 8 else ''
