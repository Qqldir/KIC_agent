"""법제처 법령 본문 JSON -> 조·항·호 단위 (계획서 §4.3).

목적: 법령 버전끼리 항·호 단위로 비교하고(갈래 A), 연결 DB가 가리키는 조문의 그 시점 문구를 꺼낸다.
사용: `from kic_agent.parse import law_json`
      `law_json.load(path)` / `law_json.versions('국가공무원 복무규정')` / `law_json.load_version(name, '20240702')`
      python -m kic_agent.parse.law_json            # data/law/ 전체 요약
      python -m kic_agent.parse.law_json --db       # law_versions/law_units/law_annexes 적재
입력: data/law/<법령명>/<시행일>_<MST>.json  (scripts/fetch_law.py 가 받아 둔 것)
출력: LawVersion(기본정보 + units + annexes + reason)

응답 구조에서 확인한 것 (#013):
  - `법령.조문.조문단위[]` : 조문번호, 조문가지번호, 조문제목, 조문내용, 조문키, 조문변경여부,
    조문이동이전/이후, 조문시행일자, 조문여부, 항[]
  - `조문여부 == '전문'` 은 장·절 제목이라 건너뛴다.
  - `항[].항번호` 는 `①`~`⑮` 다음부터 `<16>`, `<17>` 꼴로 바뀐다. 둘 다 숫자로 읽는다.
  - `항[].호[]` 가 있고 그 아래 `목[]` 이 있다. 호는 따로 단위로 둔다 —
    G6(이해충돌 세칙 제3조가 참조하는 '법 제2조제6호'는 그대로, 바뀐 곳은 제3호)을 가리려면 호 단위가 필요하다.
  - 조문마다 `<개정 2024.7.2>` 표시가 있어 조문 단위 변경일을 직접 알 수 있다.
  - `법령.별표.별표단위[].별표내용` 은 표인 경우 **셀 단위 중첩 리스트**가 그대로 온다.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from .. import config

# `<개정 2024.7.2>`, `<신설 2013.5.31, 2018.7.2>`, `<삭제 2005.6.30>`
AMEND_TAG = re.compile(r'<\s*(개정|신설|삭제|전문개정|본조신설|본조개정)\s*([^>]*)>')
# 항번호: ①~⑮ 는 동그라미, 그 뒤는 <16> 꼴
CIRCLED = {chr(0x2460 + i): i + 1 for i in range(15)}
ANGLE_NO = re.compile(r'^<\s*(\d+)\s*>$')


def hang_no(raw) -> int:
    """항번호 표기 -> 숫자. 항이 없으면 0."""
    if not raw:
        return 0
    raw = str(raw).strip()
    if raw in CIRCLED:
        return CIRCLED[raw]
    m = ANGLE_NO.match(raw)
    if m:
        return int(m.group(1))
    m = re.match(r'(\d+)', raw)
    return int(m.group(1)) if m else 0


def ho_no(raw) -> int:
    """호번호 '1.' / '3' -> 숫자."""
    m = re.match(r'\s*(\d+)', str(raw or ''))
    return int(m.group(1)) if m else 0


def amend_tags(text: str) -> list[str]:
    return [m.group(0) for m in AMEND_TAG.finditer(text or '')]


def strip_tags(text: str) -> str:
    """`<개정 …>` 표시를 뗀 본문. 문구 비교는 이 쪽으로 한다 — 표시만 바뀐 것을 개정으로 세지 않기 위해."""
    return re.sub(r'\s+', ' ', AMEND_TAG.sub('', text or '')).strip()


def _as_list(value) -> list:
    """법제처 JSON은 항목이 하나면 리스트가 아니라 dict 로 온다."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


@dataclass
class LawUnit:
    jo: int
    jo_branch: int
    hang: int
    ho: int
    text: str                 # 원문 그대로 (`<개정 …>` 포함)
    jo_title: str = ''
    tags: list[str] = field(default_factory=list)
    jo_key: str = ''
    moved_from: str = ''
    moved_to: str = ''
    changed_flag: str = ''
    unit_eff: str = ''

    @property
    def key(self) -> tuple[int, int, int, int]:
        return (self.jo, self.jo_branch, self.hang, self.ho)

    @property
    def label(self) -> str:
        s = f'제{self.jo}조' + (f'의{self.jo_branch}' if self.jo_branch else '')
        if self.hang:
            s += f' 제{self.hang}항'
        if self.ho:
            s += f' 제{self.ho}호'
        return s

    @property
    def body(self) -> str:
        return strip_tags(self.text)


@dataclass
class LawAnnex:
    no: str
    branch: str
    kind: str
    title: str
    text: str                 # 표는 셀 단위 중첩 리스트의 JSON 문자열
    unit_eff: str = ''


@dataclass
class LawVersion:
    law_id: str
    name: str
    mst: str
    effective: str
    promulgated: str
    kind: str                 # 법종구분 (법률/대통령령)
    ministry: str
    short_name: str
    change_kind: str          # 제개정구분
    reason: str               # 제개정이유
    units: list[LawUnit]
    annexes: list[LawAnnex]
    path: Path | None = None

    def unit(self, jo, jo_branch=0, hang=0, ho=0) -> LawUnit | None:
        for u in self.units:
            if u.key == (jo, jo_branch, hang, ho):
                return u
        return None

    def units_of_article(self, jo, jo_branch=0) -> list[LawUnit]:
        return [u for u in self.units if (u.jo, u.jo_branch) == (jo, jo_branch)]

    def by_key(self) -> dict[tuple, LawUnit]:
        return {u.key: u for u in self.units}


def _text_of(value) -> str:
    """`{'content': '...'}` 꼴과 문자열을 함께 받는다."""
    if isinstance(value, dict):
        return str(value.get('content', ''))
    return '' if value is None else str(value)


def _flatten(value) -> str:
    """중첩 리스트·dict 를 줄바꿈으로 이어 붙인다.

    `제개정이유`가 `{'제개정이유내용': [[줄, 줄, ...]]}` 꼴로 온다. 갈래 C 1단계가 이 글의
    의미 유사도를 쓰고(계획서 §4.10), 브리핑의 근거로도 좋다 — 복무규정 2024-07-02 개정이유에
    '육아시간을 … 8세 이하 또는 초등학교 2학년 이하 … 확대'가 그대로 적혀 있다(#013).
    """
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        return '\n'.join(_flatten(v) for v in value.values())
    if isinstance(value, list):
        return '\n'.join(_flatten(v) for v in value)
    return str(value)


def load(path) -> LawVersion:
    """법령 버전 JSON -> LawVersion. **최근 것 몇 개는 메모리에 둔다** (B21, #026).

    재생·정합성 점검은 같은 버전을 연달아 여러 번 읽는다. 자본시장법 시행령은 버전당 2.8MB라
    파싱 비용이 크고, 갈래 B 시간의 81~91%가 이 함수였다. 캐시 크기를 작게 둔 이유는
    이 PC가 RAM 8GB라서다 — 버전 하나가 수십 MB로 펼쳐지므로 넉넉히 잡으면 메모리가 터진다.
    """
    return _load_cached(str(Path(path)))


@lru_cache(maxsize=12)
def _load_cached(path_str: str) -> LawVersion:
    path = Path(path_str)
    data = json.loads(path.read_text(encoding='utf-8'))['법령']
    info = data['기본정보']
    units: list[LawUnit] = []
    for art in _as_list(data.get('조문', {}).get('조문단위')):
        if art.get('조문여부') == '전문':          # 장·절 제목
            continue
        jo = int(re.match(r'\d+', str(art.get('조문번호') or '0')).group(0))
        branch = int(art.get('조문가지번호') or 0)
        common = dict(jo=jo, jo_branch=branch, jo_title=str(art.get('조문제목') or ''),
                      jo_key=str(art.get('조문키') or ''),
                      moved_from=str(art.get('조문이동이전') or ''),
                      moved_to=str(art.get('조문이동이후') or ''),
                      changed_flag=str(art.get('조문변경여부') or ''),
                      unit_eff=str(art.get('조문시행일자') or ''))
        hangs = _as_list(art.get('항'))
        if not hangs:
            # 항이 없는 조문: 조문내용이 본문이다
            text = str(art.get('조문내용') or '')
            units.append(LawUnit(hang=0, ho=0, text=text, tags=amend_tags(text), **common))
            continue
        for h in hangs:
            hn = hang_no(h.get('항번호'))
            htext = str(h.get('항내용') or '')
            units.append(LawUnit(hang=hn, ho=0, text=htext, tags=amend_tags(htext), **common))
            for ho in _as_list(h.get('호')):
                hotext = str(ho.get('호내용') or '')
                moks = [str(m.get('목내용') or '') for m in _as_list(ho.get('목'))]
                full = ' '.join([hotext] + [m for m in moks if m])
                units.append(LawUnit(hang=hn, ho=ho_no(ho.get('호번호')), text=full,
                                     tags=amend_tags(full), **common))

    annexes = []
    for a in _as_list(data.get('별표', {}).get('별표단위')):
        content = a.get('별표내용')
        annexes.append(LawAnnex(
            no=str(a.get('별표번호') or ''), branch=str(a.get('별표가지번호') or ''),
            kind=_text_of(a.get('별표구분')), title=str(a.get('별표제목문자열') or
                                                      a.get('별표제목') or ''),
            text=content if isinstance(content, str) else json.dumps(content, ensure_ascii=False),
            unit_eff=str(a.get('별표시행일자') or '')))

    mst = path.stem.split('_')[-1]
    return LawVersion(
        law_id=str(info.get('법령ID') or ''), name=str(info.get('법령명_한글') or ''),
        mst=mst, effective=str(info.get('시행일자') or ''),
        promulgated=str(info.get('공포일자') or ''), kind=_text_of(info.get('법종구분')),
        ministry=_text_of(info.get('소관부처')), short_name=str(info.get('법령명약칭') or ''),
        change_kind=_text_of(info.get('제개정구분')),
        reason=_flatten(data.get('제개정이유')).strip(), units=units, annexes=annexes, path=path)


def folder_of(law_name: str) -> Path:
    """법령명 -> data/law/<공백 지운 이름>/ (fetch_law.py 가 쓰는 규칙)."""
    return config.LAW_DIR / re.sub(r'\s+', '', law_name)


def versions(law_name: str) -> list[tuple[str, str, Path]]:
    """법령명 -> [(시행일, MST, 경로)] 시행일 순."""
    out = []
    for p in sorted(folder_of(law_name).glob('*.json')):
        eff, _, mst = p.stem.partition('_')
        if re.fullmatch(r'\d{8}', eff):
            out.append((eff, mst, p))
    return sorted(out)


def load_version(law_name: str, effective: str) -> LawVersion | None:
    """법령명 + 시행일(YYYYMMDD 또는 YYYY-MM-DD) -> 그 버전."""
    key = effective.replace('-', '')
    for eff, _, path in versions(law_name):
        if eff == key:
            return load(path)
    return None


def version_on(law_name: str, as_of: str, by: str = 'effective') -> LawVersion | None:
    """`as_of` 날짜에 (시행 기준으로) 효력이 있던 가장 최근 버전. 재생 모드에 쓴다.

    by='promulgated' 로 주면 '그 날짜까지 공포된' 버전 중 가장 최근 것을 돌려준다.
    """
    key = as_of.replace('-', '')
    best = None
    for eff, _, path in versions(law_name):
        if by == 'effective':
            if eff <= key and (best is None or eff >= best[0]):
                best = (eff, path)
        else:
            v = load(path)
            if v.promulgated and v.promulgated <= key and (best is None or v.promulgated >= best[0]):
                best = (v.promulgated, path)
    return load(best[1]) if best else None


if __name__ == '__main__':
    import sys

    from ..store import db

    use_db = '--db' in sys.argv
    conn = None
    if use_db:
        conn = db.connect()
        db.init_schema(conn)

    for folder in sorted(p for p in config.LAW_DIR.iterdir() if p.is_dir() and p.name != 'raw'):
        files = sorted(folder.glob('*.json'))
        if not files:
            continue
        loaded = [load(p) for p in files]
        name = loaded[-1].name or folder.name
        print(f'{name:30s} 버전 {len(loaded):3d}개  '
              f'최신 {loaded[-1].effective} 조문단위 {len(loaded[-1].units):4d} '
              f'별표 {len(loaded[-1].annexes):3d}  법령ID {loaded[-1].law_id}')
        if conn:
            for v in loaded:
                if not v.law_id:
                    continue
                conn.execute('INSERT OR IGNORE INTO laws (law_id, name, short_name, ministry, kind)'
                             ' VALUES (?, ?, ?, ?, ?)',
                             (v.law_id, v.name, v.short_name, v.ministry, v.kind))
                conn.execute('INSERT OR REPLACE INTO law_versions '
                             '(law_id, mst, effective, promulgated, change_kind, reason_text) '
                             'VALUES (?, ?, ?, ?, ?, ?)',
                             (v.law_id, v.mst, v.effective, v.promulgated, v.change_kind,
                              v.reason))
                conn.executemany(
                    'INSERT OR REPLACE INTO law_units (law_id, mst, jo, jo_branch, hang, ho, '
                    'jo_title, text, amend_tags, jo_key, moved_from, moved_to, changed_flag, '
                    'unit_eff) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                    [(v.law_id, v.mst, u.jo, u.jo_branch, u.hang, u.ho, u.jo_title, u.text,
                      ' '.join(u.tags), u.jo_key, u.moved_from, u.moved_to, u.changed_flag,
                      u.unit_eff) for u in v.units])
                conn.executemany(
                    'INSERT OR REPLACE INTO law_annexes (law_id, mst, no, branch, kind, title, '
                    'text, unit_eff) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                    [(v.law_id, v.mst, a.no, a.branch, a.kind, a.title, a.text, a.unit_eff)
                     for a in v.annexes])
            conn.commit()
    if conn:
        print(db.counts(conn))
        conn.close()
