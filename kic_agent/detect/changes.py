"""법령 버전 비교 -> change_events (계획서 §4.7).

목적: 그 날짜에 공포된 법령 버전을 찾아, 직전 버전과 조·항·호 단위로 비교해 '무엇이 바뀌었나'를 만든다.
     갈래 A의 입력이다.
사용: `from kic_agent.detect import changes`
      `changes.promulgated_on('2024-07-02')` -> [LawChange]
      `changes.diff_versions(old, new)` -> [UnitChange]
입력: data/law/ 의 법령 버전 JSON (parse.law_json)
출력: LawChange(법령 + 신·구 버전 + UnitChange 목록)

**공포일 기준으로 감지한다** (시행 전에 알리기 위해). 대응 기한(due_date)은 시행일이다.
변경 판정에 세 가지를 함께 쓴다 — 법제처의 `조문변경여부`, 조문마다 붙은 `<개정 …>` 표시,
그리고 문구 자체의 diff. 표시만 바뀌고 본문이 같은 경우를 걸러내려면 diff가 필요하다.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from functools import lru_cache

from ..link import norms
from ..parse import law_json
from ..parse.law_json import LawAnnex, LawUnit, LawVersion


@dataclass
class UnitChange:
    kind: str                       # added | deleted | modified
    key: tuple                      # (조, 가지, 항, 호)
    label: str
    jo_title: str
    old: LawUnit | None = None
    new: LawUnit | None = None

    @property
    def tidy_kind(self) -> str | None:
        """정비 종류 -> None(실질 변경) / '자구 정비' / '인용 주소 정비'(B18). 신설·삭제는 None."""
        if self.kind != 'modified' or not (self.old and self.new):
            return None
        return norms.tidy_kind(self.old.body, self.new.body)

    @property
    def tidy_only(self) -> bool:
        """자구 정비뿐인가 (계획서 §4.8-2). 신설·삭제는 아니다."""
        return self.tidy_kind is not None

    @property
    def norm_diff(self) -> norms.NormDiff:
        return norms.compare(self.old.body if self.old else '',
                             self.new.body if self.new else '', quantities_only=True)


@dataclass
class AnnexChange:
    """별표 하나의 변경. 금액은 셀 단위로 뽑아 비교한다(B7)."""
    kind: str                       # added | deleted | modified
    no: str
    branch: str
    title: str
    old: LawAnnex | None = None
    new: LawAnnex | None = None

    @property
    def label(self) -> str:
        n = self.no.lstrip('0') or self.no
        return f'별표 {n}' + (f'의{self.branch.lstrip("0")}' if self.branch.strip('0') else '')

    def amounts(self) -> tuple[dict[str, int], dict[str, int]]:
        from ..parse import annex as annex_parse
        return (annex_parse.law_amounts(self.old.text) if self.old else {},
                annex_parse.law_amounts(self.new.text) if self.new else {})

    def changed_items(self) -> dict[str, tuple[int | None, int | None]]:
        """{항목: (구 금액, 신 금액)} 바뀐 것만."""
        old, new = self.amounts()
        return {k: (old.get(k), new.get(k)) for k in set(old) | set(new)
                if old.get(k) != new.get(k)}


@dataclass
class LawChange:
    law_name: str
    law_id: str
    old: LawVersion | None
    new: LawVersion
    units: list[UnitChange] = field(default_factory=list)
    annexes: list[AnnexChange] = field(default_factory=list)

    @property
    def promulgated(self) -> str:
        return self.new.promulgated

    @property
    def effective(self) -> str:
        return self.new.effective

    @property
    def is_new_law(self) -> bool:
        """제정 (직전 버전이 없다) — 갈래 C 대상."""
        return self.old is None

    def changed_articles(self) -> list[tuple[int, int]]:
        return sorted({(u.key[0], u.key[1]) for u in self.units})

    def summary(self) -> str:
        kinds = {k: sum(1 for u in self.units if u.kind == k)
                 for k in ('added', 'modified', 'deleted')}
        tidy = sum(1 for u in self.units if u.tidy_only)
        annex = f' 별표 {len(self.annexes)}곳' if self.annexes else ''
        return (f'{self.law_name} 공포 {self.promulgated} 시행 {self.effective} '
                f'({self.new.change_kind or "?"}): 신설 {kinds["added"]} '
                f'변경 {kinds["modified"]}(자구 {tidy}) 삭제 {kinds["deleted"]}{annex}')


def diff_versions(old: LawVersion | None, new: LawVersion) -> list[UnitChange]:
    """두 버전을 조·항·호 단위로 비교. 제정(old=None)이면 모든 단위를 added 로 본다."""
    if old is None:
        return [UnitChange(kind='added', key=u.key, label=u.label, jo_title=u.jo_title, new=u)
                for u in new.units]
    a, b = old.by_key(), new.by_key()
    out = []
    for key in sorted(set(a) | set(b)):
        ou, nu = a.get(key), b.get(key)
        if ou is None:
            out.append(UnitChange('added', key, nu.label, nu.jo_title, new=nu))
        elif nu is None:
            out.append(UnitChange('deleted', key, ou.label, ou.jo_title, old=ou))
        elif ou.body != nu.body:
            out.append(UnitChange('modified', key, nu.label, nu.jo_title, old=ou, new=nu))
    return out


def diff_annexes(old: LawVersion | None, new: LawVersion) -> list[AnnexChange]:
    """두 버전의 별표를 (번호, 가지번호) 기준으로 비교. 내용이 같으면 변경으로 세지 않는다."""
    def key_of(a):
        return (a.no, a.branch)
    a = {key_of(x): x for x in (old.annexes if old else [])}
    b = {key_of(x): x for x in new.annexes}
    out = []
    for key in sorted(set(a) | set(b)):
        oa, na = a.get(key), b.get(key)
        if oa is None:
            out.append(AnnexChange('added', key[0], key[1], na.title, new=na))
        elif na is None:
            out.append(AnnexChange('deleted', key[0], key[1], oa.title, old=oa))
        elif oa.text != na.text:
            out.append(AnnexChange('modified', key[0], key[1], na.title, old=oa, new=na))
    return out


def previous_version(law_name: str, new: LawVersion) -> LawVersion | None:
    """`new` 바로 앞 버전 (시행일 기준). 받아 둔 버전 중에서 고른다."""
    before = [(eff, path) for eff, _, path in law_json.versions(law_name)
              if eff < new.effective]
    return law_json.load(max(before)[1]) if before else None


@lru_cache(maxsize=1)
def promulgation_index() -> dict[str, list[tuple[str, str]]]:
    """data/law/index.csv -> {법령명: [(공포일, 시행일)]}.

    공포일을 알아내려고 버전 JSON을 전부 읽으면 재생이 느리다(공무원보수규정 한 버전이 ~850KB,
    전체 106개). 목록 CSV로 먼저 걸러내고, 해당하는 버전만 읽는다.
    """
    from .. import config
    index: dict[str, list[tuple[str, str]]] = {}
    path = config.LAW_DIR / 'index.csv'
    if not path.exists():
        return index
    with open(path, encoding='utf-8-sig') as f:
        for row in csv.DictReader(f):
            if row.get('promulgated') and row.get('effective'):
                index.setdefault(row['law'], []).append((row['promulgated'], row['effective']))
    return index


def promulgated_on(date: str, law_names: list[str] | None = None) -> list[LawChange]:
    """그 날짜에 공포된 법령 버전들 -> LawChange 목록.

    `law_names` 를 주지 않으면 data/law/ 에 받아 둔 모든 법령을 본다.
    같은 공포일에 시행일이 여러 개인 버전이 올 수 있어(#009) 각각 따로 센다.
    """
    key = date.replace('-', '')
    index = promulgation_index()
    names = law_names if law_names is not None else sorted(index) or known_laws()
    out = []
    for name in names:
        effectives = sorted({eff for prom, eff in index.get(name, []) if prom == key})
        if not effectives and name not in index:
            # index.csv 에 없는 법령은 버전 파일을 직접 읽어 확인한다
            effectives = [eff for eff, _, path in law_json.versions(name)
                          if law_json.load(path).promulgated == key]
        for eff in effectives:
            version = law_json.load_version(name, eff)
            if version is None or version.promulgated != key:
                continue
            old = previous_version(name, version)
            out.append(LawChange(law_name=version.name or name, law_id=version.law_id,
                                 old=old, new=version,
                                 units=diff_versions(old, version),
                                 annexes=diff_annexes(old, version)))
    return out


@dataclass
class RegChange:
    """KIC 내규 한 버전의 개정. 갈래 B(flow 2)의 입력이다."""
    reg_id: str
    version: str                    # 'YYYY-MM' (그 버전)
    revised_on: str                 # 'YYYY-MM-DD' (PDF 머리말 마지막 개정일)
    prev_version: str | None
    articles: list[str] = field(default_factory=list)   # 바뀐·신설된 조문 키

    def summary(self) -> str:
        from .. import config
        name = config.REGULATIONS.get(self.reg_id, {}).get('name', self.reg_id)
        where = (f'{len(self.articles)}개 조문 변경' if self.articles
                 else '바뀐 조문을 가리지 못함')
        return (f'{name} {self.version}판 개정 {self.revised_on} '
                f'(직전 {self.prev_version or "없음"}): {where}')


def reg_revised_on(conn, day: str) -> list[RegChange]:
    """그날 **개정된 KIC 내규** -> [RegChange]. 갈래 B(flow 2)의 입구다.

    감지 기준은 `reg_versions.revised_on` (PDF 머리말의 마지막 개정일)이다. 파일명은
    `(2024년도 12월 개정)`처럼 월까지만 알려 주므로 날짜로 트리거를 걸 수 없다(#029).

    **운영에서는 ALIO 최종수정일 감시가 필요하다**(`sources/alio.py`, 미구현). 재생에서는
    받아 둔 PDF의 개정일이 곧 '그날 내규가 바뀌었다'는 사실이므로 이것으로 충분하다.

    바뀐 조문은 직전 버전과 조문 단위로 비교해 가린다 — 갈래 B가 그 조문만 점검하도록
    해서 '안 바뀐 조문까지 다 점검하는' 낭비를 막는다(`b_reg_change.analyze(articles=…)`).
    """
    from .. import config
    from ..parse.regulation_pdf import parse as law_or_reg_parse
    from . import reg_diff
    rows = conn.execute(
        'SELECT reg_id, version_date, revised_on FROM reg_versions '
        'WHERE revised_on = ? ORDER BY reg_id', (day,)).fetchall()
    out = []
    for r in rows:
        reg_id, version = r['reg_id'], r['version_date']
        prev = conn.execute(
            'SELECT version_date FROM reg_versions WHERE reg_id = ? AND version_date < ? '
            'ORDER BY version_date DESC LIMIT 1', (reg_id, version)).fetchone()
        prev_version = prev['version_date'] if prev else None
        articles: list[str] = []
        if prev_version:
            files = {r['version_date']: r['file'] for r in conn.execute(
                'SELECT version_date, file FROM reg_versions WHERE reg_id = ? '
                'AND version_date IN (?, ?)', (reg_id, prev_version, version))}
            folder = config.DATA / reg_id
            try:
                old = law_or_reg_parse(folder / files[prev_version])
                new = law_or_reg_parse(folder / files[version])
                diff = reg_diff.compare(old, new)
                # `modified`(=real+minor)는 (구 키, 신 키, 변경률) 튜플이다. 신 키를 쓴다.
                articles = sorted({kn for kn, *_ in
                                   ((m[1], m) for m in diff['real'] + diff['minor'])}
                                  | set(diff['added']))
            except (KeyError, OSError):
                articles = []
        out.append(RegChange(reg_id=reg_id, version=version, revised_on=r['revised_on'],
                             prev_version=prev_version, articles=articles))
    return out


def known_laws() -> list[str]:
    """data/law/ 에 버전을 받아 둔 법령명 목록 (폴더 이름이 아니라 본문의 법령명)."""
    from .. import config
    names = []
    for folder in sorted(p for p in config.LAW_DIR.iterdir()
                         if p.is_dir() and p.name not in config.NON_LAW_DIRS | {'_other'}):
        files = sorted(folder.glob('*.json'))
        if files:
            names.append(law_json.load(files[-1]).name or folder.name)
    return names
