"""의미 검색 (B13, 계획서 §4.6).

측정 결과와 설계 결정은 DEVLOG #015. 여기서는 그 결론이 깨지지 않도록 고정한다.
  - 검색기 기본값이 정답 연결을 상위에 올리는가 (recall)
  - 검색이 **스스로 찾은 연결**만으로 G1 판정이 나오는가 (#013의 '연결이 주어진 것' 한계 해소)

사용: python -m pytest tests/test_semantic.py -q
"""
import pytest

from kic_agent import config
from kic_agent.link import semantic

# (reg_id, 조문키, KIC 버전, 법령명, 정답 조문 번호들) — 근거는 #004·#015 원문 대조
RETRIEVAL_GOLD = [
    ('vacation_rule', '제18조', '2024-01', '국가공무원 복무규정', (20,)),
    ('vacation_rule', '제17조', '2025-02', '국가공무원 복무규정', (20,)),
    ('security_rule', '제14조', '2021-03', '보안업무규정', (8, 9, 10)),
    ('security_rule', '제15조', '2021-03', '보안업무규정', (8, 9, 10)),
    ('conflict_prevention_rule', '제14조', '2025-01', '공직자의 이해충돌 방지법', (21,)),
    ('conflict_prevention_rule', '제15조', '2025-01', '공직자의 이해충돌 방지법', (22,)),
]


def test_tokenizers():
    assert semantic.tok_char('가나다라', 3) == ['가나다', '나다라']
    assert semantic.tok_space('가나 다라, 마바') == ['가나', '다라', '마바']
    # 공백 토큰은 조사를 떼지 못한다 — #015에서 recall@1 0.625로 떨어진 이유
    assert '비밀취급인가를' in semantic.tok_space('비밀취급인가를 받은 사람')


@pytest.mark.parametrize('reg_id,article_key,version,law_name,jos', RETRIEVAL_GOLD,
                         ids=[f'{r[0]}-{r[1]}' for r in RETRIEVAL_GOLD])
def test_default_retriever_finds_gold_in_top5(reg_id, article_key, version, law_name, jos):
    """기본 검색기가 정답 조문을 상위 5위 안에 올린다 (§4.6 완료 기준 recall@5 ≥ 0.75)."""
    query = semantic.reg_article(reg_id, article_key, version)
    assert query is not None
    pool = list(semantic.law_corpus(semantic.field_pool(reg_id), ''))
    hits = semantic.search(query, pool, semantic.default_retriever(), topk=5)
    found = [(u.source, u.key[0]) for _, u in hits]
    assert any(source == law_name and jo in jos for source, jo in found), found


def test_rule_relation_rejects_unrelated():
    """관계 없는 쌍은 'none' 으로 버린다. 안 버리면 연결 DB가 쓰레기로 찬다."""
    relation, _, _ = semantic.rule_relation(
        '제6조(부서) 공사에 경영기획실, 운용전략실, 준법지원실을 둔다.',
        '① 임신 중인 여성공무원은 1일 2시간의 범위에서 모성보호시간을 사용할 수 있다.')
    assert relation == 'none'


def test_rule_relation_catches_wording_borrow():
    """문구 차용은 잡는다 — 이해충돌 세칙 제14조 ↔ 법 제21조 (문구 일치 84%, #004)."""
    relation, confidence, _ = semantic.rule_relation(
        '사장은 법 제21조에 따라 임직원이 위반한 사실을 발견한 경우에는 해당 임직원에게 '
        '위반사실을 즉시 시정할 것을 명하고 계속 불이행할 경우 해당 임직원의 직무를 '
        '중지하거나 취소하는 등 필요한 조치를 하여야 한다.',
        '소속기관장은 공직자가 위반한 사실을 발견한 경우에는 해당 공직자에게 위반사실을 '
        '즉시 시정할 것을 명하고 계속 불이행할 경우 그 공직자의 직무를 중지하거나 '
        '취소하는 등 필요한 조치를 하여야 한다.')
    assert relation == 'wording'
    assert confidence > 0.5


@pytest.mark.skipif(not config.DB_PATH.exists(), reason='data/kic.db 없음')
def test_g1_found_without_manual_link():
    """#013의 한계 해소: 사람이 넣은 연결(method='manual')을 빼고도 G1을 잡는다.

    의미 검색이 찾은 연결(method='semantic')만으로 휴가세칙 제18조 needs_change 가 나와야 한다.
    """
    from kic_agent.pipeline import run_day
    from kic_agent.store import db
    conn = db.connect()
    try:
        semantic_links = conn.execute(
            "SELECT count(*) FROM links WHERE method='semantic'").fetchone()[0]
        if not semantic_links:
            pytest.skip('의미 검색 연결이 없다 (python -m kic_agent.store.build --reset)')
        conn.execute("UPDATE links SET status='rejected' WHERE method='manual'")
        conn.commit()
        found = run_day('2024-07-02', conn=conn)
        hit = [f for f in found if f.reg_id == 'vacation_rule' and f.article_key == '제18조']
        assert hit, '휴가세칙 제18조 판정이 없다'
        assert hit[0].verdict == 'needs_change'
        assert hit[0].link_method == 'semantic'
    finally:
        conn.execute("UPDATE links SET status='candidate' WHERE method='manual'")
        conn.commit()
        conn.close()
