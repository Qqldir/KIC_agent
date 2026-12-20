"""인용 주소 정비 판정 (B18, DEVLOG #025).

법령이 어떤 조문을 항·호로 재편하면 그 조문을 인용하던 다른 조문의 **주소 표기가 함께 바뀐다.**
가리키는 내용은 그대로이므로 인용하는 쪽에는 실질 변경이 아니다. 이것을 실질 변경으로 보아
12년 재생의 유일한 오탐이 났다(#023).

고정하는 것
  - `제178조` -> `제178조제1항제1호` 처럼 **주소가 구체화된 것만** 정비로 본다
  - `제2조제6호` -> `제2조제3호` 처럼 **다른 곳을 가리키면** 실질 변경이다 (G6의 핵심)
  - 수치가 함께 바뀌면 실질 변경이다
  - 그 오탐(내부통제기준 제20조, 2019-08-20)이 no_impact 가 되고, 인용 대상인
    자본시장법 시행령 제178조 **자체는 실질 변경으로 남는다**
  - G5(자구 정비)·G6(다른 호 변경)의 기존 판정이 깨지지 않는다

사용: python -m pytest tests/test_citation_tidy.py -q
"""
import pytest

from kic_agent.detect import changes
from kic_agent.link import norms
from kic_agent.pipeline import run_day
from kic_agent.store import db

DECREE = '자본시장과 금융투자업에 관한 법률 시행령'


@pytest.fixture(scope='module')
def conn():
    with db.connect() as c:
        yield c


@pytest.mark.parametrize('old,new,expected', [
    # 주소가 구체화됐을 뿐 — 정비 (그 오탐의 실제 문구)
    ('제178조에 따른 장외거래 방법에 의하여 매매가 이루어지는 주권',
     '제178조제1항제1호에 따른 장외거래 방법에 의하여 매매가 이루어지는 주권', '인용 주소 정비'),
    ('제64조제2항에 따른 상품', '제64조제2항제1호에 따른 상품', '인용 주소 정비'),
    # 주소 구체화 + 자구 정비가 겹쳐도 정비
    ('제3조에 따른 자가 신청한다', '제3조제1항에 따른 사람이 신청한다', '인용 주소 정비'),
    # 다른 곳을 가리킨다 — 실질 변경 (G6가 이 구분에 달려 있다)
    ('법 제2조제6호에 따른 자로 한다', '법 제2조제3호에 따른 자로 한다', None),
    ('제10조에 따른 인가', '제11조에 따른 인가', None),
    # 수치가 함께 바뀌면 실질 변경
    ('기간은 24개월로 하고 제5조에 따른다', '기간은 36개월로 하고 제5조제1항에 따른다', None),
    # 인용 말고 다른 곳도 바뀌면 실질 변경
    ('제5조에 따른 보고는 분기마다 한다', '제5조제1항에 따른 보고는 월마다 한다', None),
])
def test_tidy_kind(old, new, expected):
    assert norms.tidy_kind(old, new) == expected


def test_pure_wording_tidy_still_labeled_separately():
    """자구 정비는 '자구 정비'로 남는다 — 인용 주소 정비와 구분된다 (G5)."""
    assert norms.tidy_kind('제24조의 규정에 의한 자', '제24조에 따른 사람') == '자구 정비'


def test_citation_count_must_match():
    """인용 개수가 달라지면 주소 정비가 아니다 — 인용이 추가·삭제된 것이다."""
    assert not norms.citation_refined_only('제5조에 따른다', '제5조 및 제6조에 따른다')


def test_the_false_alarm_unit_is_now_tidy():
    """그 오탐 단위(제64조②1호)가 '인용 주소 정비'로 분류되고,
    인용 대상인 제178조 **자체는 실질 변경으로 남는다.**"""
    found = [c for c in changes.promulgated_on('2019-08-20', [DECREE])
             if c.effective == '20190820']
    assert found, '2019-08-20 시행 버전이 있어야 한다'
    units = found[0].units
    cited = [u for u in units if u.key[0] == 64 and u.key[2] == 2 and u.key[3] == 1]
    assert cited, '제64조 제2항 제1호 변경이 있어야 한다'
    assert cited[0].tidy_kind == '인용 주소 정비'
    # 제178조는 실제로 재편됐다(제1항 제3·4호 삭제) — 그쪽은 실질 변경이어야 한다
    target = [u for u in units if u.key[0] == 178]
    assert target, '제178조 변경이 있어야 한다'
    assert all(u.tidy_kind is None for u in target), [u.tidy_kind for u in target]


def test_false_alarm_gone_from_replay(conn):
    """2019-08-20 재생에서 내부통제기준 제20조가 더 이상 needs_change 가 아니다."""
    found = run_day('2019-08-20', conn=conn)
    icb = [f for f in found if f.reg_id == 'inner_control_stand']
    assert icb, '내부통제기준 판정이 하나는 있어야 한다'
    assert all(f.verdict != 'needs_change' for f in icb), [f.verdict for f in icb]
    assert any('인용 주소' in f.rationale for f in icb), [f.rationale for f in icb]


def test_g5_g6_unchanged(conn):
    """G5(자구 정비)·G6(참조하지 않는 호 변경)의 기존 판정이 깨지지 않는다."""
    g5 = [f for f in run_day('2020-06-09', conn=conn)
          if f.reg_id == 'inner_control_stand' and f.article_key == '제1조']
    assert g5 and all(f.verdict == 'no_impact' for f in g5), [f.verdict for f in g5]

    g6 = [f for f in run_day('2026-03-24', conn=conn)
          if f.reg_id == 'conflict_prevention_rule' and f.article_key == '제3조']
    assert g6 and g6[0].verdict == 'no_impact', g6[0].verdict if g6 else None
    assert '제6호' in g6[0].rationale and '제3호' in g6[0].rationale
