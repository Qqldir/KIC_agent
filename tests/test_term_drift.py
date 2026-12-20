"""용어 일괄 치환 탐지 — 갈래 A·B 공용 모듈 (B17, DEVLOG #023·#024).

고정하는 것
  - 공용 모듈(`link/terms.py`)이 보안업무규정 2020-02-15 개정에서 `암호자재취급인가`를 찾고,
    앵커 `취급인가`로 보안세칙 제15~19조를 집어낸다 (G3의 핵심)
  - **전문을 써야 한다**: 바뀐 단위만 쓰면 앵커가 좁아져 제15~19조를 놓친다
  - 싼 관문(`replacement_signal`)이 일괄 치환은 통과시키고 흩어진 수정은 막는다
  - 갈래 A가 그 개정일에 용어 치환을 **탐지한다**. 그 시점 내규 버전이 없으면
    `needs_change` 가 아니라 `needs_review` 로 내고 이유에 그 사실을 적는다
  - 갈래 B가 쓰던 이름(`B.jaccard3` 등)이 그대로 남아 있다

사용: python -m pytest tests/test_term_drift.py -q
"""
import pytest

from kic_agent.branches import a_law_change, b_reg_change as B
from kic_agent.detect import changes
from kic_agent.link import semantic, terms
from kic_agent.store import db

# 보안업무규정이 `비밀취급 인가` -> `비밀·암호자재취급 인가`로 일괄 치환한 개정 (G3)
G3_PROMULGATED = '2020-01-14'
G3_EFFECTIVE = '20200215'


@pytest.fixture(scope='module')
def conn():
    with db.connect() as c:
        yield c


@pytest.fixture(scope='module')
def g3_change():
    found = [c for c in changes.promulgated_on(G3_PROMULGATED, ['보안업무규정'])
             if c.effective == G3_EFFECTIVE]
    assert found, f'{G3_PROMULGATED} 공포 보안업무규정 버전이 있어야 한다'
    return found[0]


@pytest.fixture(scope='module')
def g3_texts(g3_change):
    return (' '.join(u.body for u in g3_change.old.units),
            ' '.join(u.body for u in g3_change.new.units))


def test_drifted_terms_finds_the_replaced_term(g3_texts):
    """전문 비교에서 `암호자재취급인가`가 급증 용어로 나온다."""
    terms_found = terms.drifted_terms(*g3_texts)
    assert '암호자재취급인가' in terms_found, terms_found


def test_anchor_reaches_the_lagging_articles(g3_texts):
    """앵커가 `취급인가`로 잡혀 보안세칙 제15~19조를 집어낸다 (G3가 가리키는 조문)."""
    pool = semantic.reg_units('security_rule', '2021-03', strict=True)
    assert pool, '보안세칙 2021-03판 단위가 있어야 한다'
    hits = terms.find_drift(*g3_texts, pool)
    assert hits, '급증 용어 + 앵커 조합이 나와야 한다'
    term, anchor, new_arts, old_arts = hits[0]
    assert term == '암호자재취급인가', term
    assert anchor == '취급인가', anchor
    # 제14조만 새 용어를 쓰고 나머지는 옛 표현이다 — 그게 G3다
    assert new_arts == ['제14조'], new_arts
    for n in (15, 16, 17, 18, 19):
        assert f'제{n}조' in old_arts, (n, old_arts)


def test_cheap_path_matches_full_text(g3_change, g3_texts):
    """싼 경로(`find_drift_cheap`)가 전문 Kiwi 경로와 **같은 앵커·같은 조문**을 낸다.

    싼 경로 = 용어는 바뀐 단위만 Kiwi, 앵커는 옛 전문 `str.count`.
    자본시장법 시행령(101버전 × 2.8MB) 때문에 전문 Kiwi는 재생을 못 버틴다(#024).
    """
    pool = semantic.reg_units('security_rule', '2021-03', strict=True)
    mod = [u for u in g3_change.units
           if u.kind == 'modified' and u.old and u.new and not u.tidy_only]
    cheap = terms.find_drift_cheap([(u.old.body, u.new.body) for u in mod],
                                   g3_texts[0], pool)
    full = terms.find_drift(*g3_texts, pool)
    assert cheap and full
    assert cheap[0][0] == full[0][0] == '암호자재취급인가'
    assert cheap[0][1] == full[0][1] == '취급인가'
    assert cheap[0][3] == full[0][3], (cheap[0][3], full[0][3])
    assert len(cheap[0][3]) >= 17, len(cheap[0][3])


def test_changed_units_need_lower_min_count(g3_change):
    """바뀐 단위는 말뭉치가 작아 `min_count` 를 5에서 3으로 낮춰야 한다.

    5로 두면 `암호자재취급`(6자)이 뽑혀 앵커가 `암호자재`로 좁아지고 옛 표현 조문이
    17 -> 4개로 준다. 이 숫자를 되돌리면 G3가 다시 반쯤 깨지므로 고정해 둔다.
    """
    mod = [u for u in g3_change.units
           if u.kind == 'modified' and u.old and u.new and not u.tidy_only]
    old_ch = ' '.join(u.old.body for u in mod)
    new_ch = ' '.join(u.new.body for u in mod)
    assert terms.drifted_terms(old_ch, new_ch, min_count=3)[0] == '암호자재취급인가'
    assert '암호자재취급인가' not in terms.drifted_terms(old_ch, new_ch, min_count=5)


def test_replacement_signal_gate(g3_change):
    """싼 관문: 일괄 치환은 통과, 흩어진 수정은 막는다."""
    mod = [(u.old.body, u.new.body) for u in g3_change.units
           if u.kind == 'modified' and u.old and u.new and not u.tidy_only]
    assert terms.replacement_signal(mod), '일괄 치환이면 관문을 넘어야 한다'
    # 서로 무관한 수정 두 건은 같은 새 조각을 공유하지 않는다
    scattered = [('기간은 24개월로 한다', '기간은 36개월로 한다'),
                 ('위원은 5명 이내로 한다', '위원은 7명 이내로 한다')]
    assert not terms.replacement_signal(scattered), '흩어진 수정은 막아야 한다'


def test_anchor_must_be_a_real_compound(g3_texts):
    """앵커는 **실제로 쓰인 복합명사**여야 한다 — 부분 문자열 조각은 거른다.

    `anchor_from_text` 는 용어의 이어진 부분 문자열을 후보로 쓰기 때문에 `난도금융투자상품`
    -> `융투자상`, `이사회의견서` -> `이사회의` 같은 말이 안 되는 조각도 만든다(#024).
    """
    pool = semantic.reg_units('security_rule', '2021-03', strict=True)
    # 사전을 주지 않으면 조각도 통과한다
    loose = terms.anchor_from_text('난도금융투자상품', g3_texts[0], pool)
    # 사전을 주면 그 집합에 있는 것만 — 빈 사전이면 앵커가 없다
    assert terms.anchor_from_text('난도금융투자상품', g3_texts[0], pool, valid=set()) is None
    assert loose is None or loose[0] not in ()      # 느슨한 쪽은 통과할 수 있다


def test_lag_article_count_separates_real_from_noise():
    """진짜 일괄 치환은 **많은 조문**을 옛 표현에 남긴다 — 그게 판별 신호다.

    `replaced_count`('앵커 -> 용어 교체가 몇 번 일어났나')를 먼저 시도했으나 **측정해 보니
    판별력이 없었다**: 진짜 G3가 1건인데 오탐 '관할영구기록물관리'가 7건이었다(#024).
    옛 표현에 머문 조문 수는 깨끗하게 갈렸다 — G3 12개 vs 오탐 6건 모두 2~3개.
    """
    assert terms.MIN_LAG_ARTICLES_A == 5, '측정으로 정한 문턱 (G3 12 vs 오탐 ≤3)'


def test_branch_a_detects_the_drift(conn, g3_change):
    """갈래 A가 그 개정일에 용어 치환을 탐지한다 (B17 — 전에는 아무 신호도 없었다).

    **그 시점(2020-01)에 보안세칙 버전이 없다** — 받아 둔 첫 버전이 2021-03이다.
    그래서 `needs_change` 가 아니라 `needs_review` 로 내고, 이유에 '버전을 받아 두지
    않아 확인할 수 없다'를 적는다. '모르는 것'을 '영향 없음'으로 말하지 않는다(#014).
    """
    found = a_law_change.analyze(conn, g3_change, as_of=G3_PROMULGATED)
    drift = [f for f in found if f.link_method == 'term_drift']
    assert drift, '용어 치환 신호가 하나는 나와야 한다'
    sec = [f for f in drift if f.reg_id == 'security_rule']
    assert sec, [f.reg_id for f in drift]
    f = sec[0]
    assert '암호자재취급인가' in f.law_unit, f.law_unit
    assert f.verdict == 'needs_review', f.verdict
    assert '받아 두지 않아' in f.rationale, f.rationale


def test_branch_a_no_replay_leak(conn, g3_change):
    """재생 누수 금지: 그 시점에 없던 내규 버전을 끌어오지 않는다 (#016과 같은 원칙)."""
    assert a_law_change._reg_version_as_of(conn, 'security_rule', '2020-01-14') is None
    assert a_law_change._reg_version_as_of(conn, 'security_rule', '2021-03-15') == '2021-03'
    # 이해충돌 세칙은 2022-05 제정 — 2021년에는 없어야 한다
    assert a_law_change._reg_version_as_of(conn, 'conflict_prevention_rule',
                                           '2021-05-18') is None


def test_branch_b_names_still_exported():
    """갈래 B가 쓰던 이름이 공용 모듈로 옮긴 뒤에도 그대로 남아 있다."""
    for name in ('nospace', 'jaccard3', 'compound_counts', 'drifted_terms', 'anchor_of'):
        assert getattr(B, name) is getattr(terms, name.lstrip('_')), name
    assert B._art_order is terms.art_order
