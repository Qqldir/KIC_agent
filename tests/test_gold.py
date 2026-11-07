"""백테스트 정답 씨드 검증과 평가 자리 (B5, 계획서 §7).

지금 하는 것: `analysis/backtest_seed.csv`가 형식에 맞고, 가리키는 조문·법령·날짜가 실제로
             존재하는지 확인한다. 정답표가 틀리면 그 뒤 평가가 전부 의미 없어지기 때문이다.
아직 못 하는 것: 파이프라인이 그 판정을 내는지 (B4 이후). `xfail`로 자리를 잡아 둔다.

사용: python -m pytest tests/test_gold.py -q
      python -m pytest tests/test_gold.py -q --runxfail    # 구현 뒤 실제로 통과하는지 보기
"""
import csv
import re
from datetime import date

import pytest

from kic_agent import config
from kic_agent.link.explicit import canonical_law
from kic_agent.parse.regulation_pdf import parse, version_date

SEED = config.ANALYSIS / 'backtest_seed.csv'

BRANCHES = {'A', 'B', 'C'}
VERDICTS = {'needs_change', 'no_impact', 'needs_review', 'new_article_needed', 'standard_gap'}
RELATIONS = {'direct_ref', 'wording', 'benchmark', 'numeric'}
LABEL_STATUS = {'draft', 'confirmed'}


@pytest.fixture(scope='session')
def seed() -> list[dict]:
    with open(SEED, encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def test_seed_exists_and_has_all_cases(seed):
    ids = [r['id'] for r in seed]
    assert len(ids) == len(set(ids)), '중복 id'
    for base in ('G1', 'G2', 'G3', 'G4', 'G5', 'G6'):
        assert base in ids, f'{base} 가 없다'
    assert sum(1 for i in ids if i.startswith('G7-')) == 11, 'G7은 2016~2026년 11건'
    assert {'G3b', 'G4b'} <= set(ids), '갈래 B 기대(G3b·G4b)가 있어야 한다'


def test_seed_enums(seed):
    for r in seed:
        assert r['expected_branch'] in BRANCHES, r
        assert r['expected_verdict'] in VERDICTS, r
        assert r['relation_type'] in RELATIONS, r
        assert r['label_status'] in LABEL_STATUS, r


def test_seed_dates(seed):
    """날짜는 ISO 형식이고, 공포 <= 시행 <= KIC 반영 순서여야 한다."""
    for r in seed:
        prom, eff, kic = (r['law_change_promulgated'], r['law_change_effective'],
                          r['kic_revised_on'])
        for value in (prom, eff, kic):
            assert value == '' or re.fullmatch(r'\d{4}-\d{2}-\d{2}', value), (r['id'], value)
        assert prom and eff, r['id']
        assert date.fromisoformat(prom) <= date.fromisoformat(eff), f'{r["id"]} 공포 > 시행'
        if kic:
            assert date.fromisoformat(eff) <= date.fromisoformat(kic), \
                f'{r["id"]} 시행 > KIC 반영 — 법령보다 먼저 반영했다는 뜻이 되어 이상하다'


def test_seed_law_names_resolvable(seed):
    """정답표의 법령명이 config/law_pool.json 어휘에 있어야 한다 (law_id 조회 가능)."""
    unknown = sorted({r['law_name'] for r in seed if canonical_law(r['law_name']) is None})
    assert not unknown, f'어휘에 없는 법령명: {unknown}'


def test_seed_law_versions_collected(seed):
    """정답표가 가리키는 법령 버전이 data/law/ 에 실제로 받아져 있어야 한다."""
    with open(config.LAW_DIR / 'index.csv', encoding='utf-8-sig') as f:
        have = {(r['law'], r['effective']) for r in csv.DictReader(f)}
    missing = [(r['id'], r['law_name'], r['law_change_effective']) for r in seed
               if (r['law_name'], r['law_change_effective'].replace('-', '')) not in have]
    assert not missing, f'안 받아 둔 법령 버전: {missing}'


def test_seed_reg_folders_and_articles_exist(seed):
    """정답표의 규정 폴더가 있고, 조문 키가 실제 PDF에 있어야 한다.

    `제14조~제19조`처럼 범위로 적은 것과 `(해당 조문 없음)`(갈래 B 누락 사례)은 건너뛴다.
    """
    cache: dict[str, set] = {}
    problems = []
    for r in seed:
        folder = config.DATA / r['reg_folder']
        if not folder.is_dir():
            problems.append(f'{r["id"]}: 폴더 없음 {r["reg_folder"]}')
            continue
        key = r['article_key']
        if key.startswith('별표') or '~' in key or '·' in key or key.startswith('('):
            continue
        if r['reg_folder'] not in cache:
            latest = max((version_date(p.name), p) for p in folder.glob('*.pdf')
                         if version_date(p.name))
            cache[r['reg_folder']] = set(parse(latest[1])['articles'])
        if key not in cache[r['reg_folder']]:
            problems.append(f'{r["id"]}: {r["reg_folder"]} 최신판에 {key} 가 없다')
    assert not problems, '\n'.join(problems)


def test_seed_matches_devlog_counts(seed):
    """#004에서 센 갈래·판정 분포와 같은지. 정답표가 조용히 바뀌는 것을 막는다."""
    by_branch = {b: sum(1 for r in seed if r['expected_branch'] == b) for b in BRANCHES}
    assert by_branch == {'A': 16, 'B': 2, 'C': 1}, by_branch
    assert sum(1 for r in seed if r['expected_verdict'] == 'no_impact') == 2, '헛경보 시험 2건'


# ───────── 파이프라인 평가 (갈래 A, B4) ─────────
#
# DB가 있어야 돈다. 없으면 건너뛴다:  python -m kic_agent.store.build --reset

pytestmark_db = pytest.mark.skipif(not config.DB_PATH.exists(),
                                   reason='data/kic.db 없음 (python -m kic_agent.store.build)')


def verdicts_for(findings, reg_id, article_key) -> set[str]:
    return {f.verdict for f in findings if f.reg_id == reg_id and f.article_key == article_key}


@pytestmark_db
def test_g1_replay_detects_vacation_rule():
    """G1 (계획서 §4.13 M0 완료 기준): run_range(2024-06-25, 2024-07-10) 에서
    국가공무원 복무규정 2024-07-02 개정을 감지하고 휴가세칙 제18조를 needs_change 로 낸다.
    LLM 없이 규칙(연결 + 규범 요소 비교)만으로."""
    from kic_agent.pipeline import run_range
    found = run_range('2024-06-25', '2024-07-10')
    assert verdicts_for(found, 'vacation_rule', '제18조') == {'needs_change'}
    # 같은 개정에서 제17조(모성보호)는 자구 정비뿐이라 헛경보를 내지 않는다
    assert verdicts_for(found, 'vacation_rule', '제17조') == {'no_impact'}


@pytestmark_db
def test_g2_motherhood_protection():
    """G2: 복무규정 제20조④ 2025-07-22 개정 -> 휴가세칙 제17조 needs_change."""
    from kic_agent.pipeline import run_day
    found = run_day('2025-07-22')
    assert verdicts_for(found, 'vacation_rule', '제17조') == {'needs_change'}


@pytestmark_db
def test_g5_tidy_only_is_no_impact():
    """G5 (§4.8 완료 기준): 한국투자공사법 2020-06-09 타법개정은 자구 정비뿐이라
    내부통제기준 제1조가 no_impact. 그날 needs_change 는 하나도 없어야 한다."""
    from kic_agent.pipeline import run_day
    found = run_day('2020-06-09')
    assert verdicts_for(found, 'inner_control_stand', '제1조') == {'no_impact'}
    assert [f for f in found if f.verdict == 'needs_change'] == []


@pytestmark_db
def test_g6_other_ho_changed_is_no_impact():
    """G6 (§4.8-3): 이해충돌 세칙 제3조는 법 제2조제6호를 참조하는데 2026-03-24 개정이 바꾼 곳은
    제2조제3호다. 참조한 호와 바뀐 호를 비교해 no_impact 를 내야 한다."""
    from kic_agent.pipeline import run_day
    found = run_day('2026-03-24')
    assert verdicts_for(found, 'conflict_prevention_rule', '제3조') == {'no_impact'}
    assert [f for f in found if f.verdict == 'needs_change'] == []
    reason = next(f.rationale for f in found
                  if f.reg_id == 'conflict_prevention_rule' and f.article_key == '제3조')
    assert '제6호는 그대로' in reason and '제3호' in reason


NEW_LAW_DAY = '2021-05-18'


@pytest.mark.skipif(not (config.LAW_DIR / 'new' / NEW_LAW_DAY / 'list.json').exists(),
                    reason=f'python -m kic_agent.sources.law_api {NEW_LAW_DAY} 먼저')
def test_g4_new_law_replay():
    """G4 (§4.10 완료 기준): 2021-05-18 공포분에서 이해충돌방지법이 1단계를 통과하고,
    2단계가 법 제21·22조를 new_article_needed 로 낸다. 무관한 법령은 1단계에서 탈락한다."""
    from kic_agent.branches import c_new_law
    results, findings = c_new_law.run_day(NEW_LAW_DAY, verbose=False)

    # 1단계: 이해충돌방지법 통과, 그날 공포분의 대부분은 탈락
    conflict = next(r for r in results if r.law_name == '공직자의 이해충돌 방지법')
    assert conflict.passed, conflict.line()
    passed = [r for r in results if r.passed]
    assert len(passed) <= 6, [r.law_name for r in passed]
    for name in ('항공안전법', '점자법', '체육시설의 설치ㆍ이용에 관한 법률', '근로기준법'):
        other = next((r for r in results if r.law_name == name), None)
        if other:
            assert not other.passed, other.line()

    # 2단계: 법 제21·22조가 '내규 신설 필요'에 들어 있다
    need = [f for f in findings
            if f.verdict == 'new_article_needed' and '이해충돌' in f.law_name]
    assert need, findings
    draft = need[0].draft_text
    assert '제21조' in draft and '제22조' in draft, draft


@pytest.mark.skipif(not (config.LAW_DIR / 'new' / NEW_LAW_DAY / 'list.json').exists(),
                    reason='갈래 C 입력 없음')
def test_c_replay_has_no_future_leak():
    """재생 누수 금지: 2021-05-18 시점 KIC 조문 풀에 2022-05 제정 이해충돌 세칙이 없어야 한다.

    느슨하게 두면 '그때 없던 내규'를 답으로 써서 '내규 신설 필요'를 못 낸다(#016).
    """
    from kic_agent.branches.c_new_law import kic_pool
    sources = {u.source for u in kic_pool(NEW_LAW_DAY)}
    assert 'conflict_prevention_rule' not in sources, sources
    assert 'vacation_rule' in sources, sources


@pytest.mark.skipif(not (config.LAW_DIR / 'new' / NEW_LAW_DAY / 'list.json').exists(),
                    reason='갈래 C 입력 없음')
def test_c_routes_known_law_to_branch_a():
    """이미 연결 DB에 있는 법령은 갈래 C가 아니라 갈래 A가 맡는다."""
    from kic_agent.branches.c_new_law import known_law_ids
    known = known_law_ids(NEW_LAW_DAY)
    assert '010817' in known, '자본시장법 시행령(내부통제기준 제20조가 인용)이 known 이어야'
    assert '014082' not in known, '이해충돌방지법은 2021-05-18 시점에 아직 모르는 법이어야'


def test_duty_units_skips_definitions():
    """정의 조항을 '기관 의무'로 세지 않는다 (#016: 항공안전법 16개·근로기준법 91개 오탐)."""
    from kic_agent.branches import c_new_law
    from kic_agent.parse import law_json
    from pathlib import Path as _P
    folder = config.LAW_DIR / 'new' / NEW_LAW_DAY
    listing = folder / 'list.json'
    if not listing.exists():
        pytest.skip('갈래 C 입력 없음')
    import json as _json
    rows = _json.loads(listing.read_text(encoding='utf-8'))
    row = next((r for r in rows if r.get('법령명한글') == '항공안전법'), None)
    if row is None:
        pytest.skip('항공안전법 없음')
    path = _P(folder / f'{row["법령일련번호"]}_{row["시행일자"]}.json')
    duties = c_new_law.duty_units(law_json.load(path))
    assert len(duties) <= 3, [u.label for u in duties]
    assert all('말한다' not in u.body for u in duties)


@pytestmark_db
def test_g7_pay_link_all_years():
    """G7 (B7 선행): 공무원보수규정 별표 32 차관 연봉이 오른 해마다 임원보수규정 별표1을
    needs_change 로 낸다. 금액은 셀 단위로 읽는다."""
    from kic_agent.pipeline import run_range
    found = [f for f in run_range('2015-01-01', '2026-12-31') if f.reg_id == 'exec_pay_rule']
    changed = [f for f in found if f.verdict == 'needs_change']
    years = sorted({f.due_date[:4] for f in changed})
    # 2016년은 그 시점에 받아 둔 임원보수규정 버전이 없어(첫 버전 2016-03) 비교 대상이 없다
    assert years == [str(y) for y in range(2017, 2027)], years
    # 차관 연봉이 그대로인 별표 32 개정에는 헛경보를 내지 않는다
    assert [f for f in found if f.verdict == 'no_impact'], '금액 불변 개정이 no_impact 로 잡혀야'
    # 수정안 초안에 바꿀 금액이 들어 있다
    draft = next(f.draft_text for f in changed if f.due_date.startswith('2024'))
    assert '225,744' in draft and '231,388' in draft


def test_annex_cell_parsing():
    """별표를 셀 단위로 읽는다 (#002 한계 해소). 양쪽 모두 원문 대조로 확인한 값."""
    from kic_agent.parse import annex, law_json
    from kic_agent.parse.regulation_pdf import parse as parse_pdf

    v = law_json.load_version('공무원보수규정', '20240105')
    table = next(a for a in v.annexes if a.no == '0032' and a.branch in ('00', ''))
    amounts = annex.law_amounts(table.text)
    assert annex.find_amount(amounts, '차관 및', '차관') == 141143
    assert annex.find_amount(amounts, '장관 및', '장관') == 145332

    kic = parse_pdf(config.DATA / 'exec_pay_rule' / '임원보수규정(24년 3월 개정).pdf')
    items = annex.reg_amounts(kic['annex_lines'], '별표1')
    assert items == {'사장': 230936, '감사': 184740, '이사': 184740}
