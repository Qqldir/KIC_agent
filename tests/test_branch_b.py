"""갈래 B — 내규 변경 정합성 점검 (B14, 계획서 §4.9).

측정과 설계 근거는 DEVLOG #021. 여기서는 그 결론이 깨지지 않도록 고정한다.
  - G3b: 보안세칙 2021-03판이 옛 용어에 머문 것을 잡는가
  - G4b: 이해충돌 세칙 2022-05판에 법 제21·22조 대응 조문이 없는 것을 잡는가
  - 변형 시험: 수치를 가짜로 바꾸면 잡고, 원문 그대로면 가만히 있는가
  - 헛경보를 만들던 네 가지 구멍이 다시 열리지 않는가

사용: python -m pytest tests/test_branch_b.py -q
"""
import pytest

from kic_agent.branches import b_reg_change as B
from kic_agent.parse import law_json
from kic_agent.store import db


@pytest.fixture(scope='module')
def conn():
    with db.connect() as c:
        yield c


def flags(found):
    return [f for f in found if f.verdict != 'no_impact']


def test_g3b_old_terminology(conn):
    """G3b: 법령이 '비밀·암호자재취급 인가'로 바꾼 말을 보안세칙이 아직 안 받았다."""
    found = B.analyze(conn, 'security_rule', '2021-03')
    drift = [f for f in flags(found) if f.link_method == 'term_drift'
             and '암호자재' in f.law_unit]
    assert drift, '용어 급변 지적이 있어야 한다'
    # G3가 가리키는 제15~19조가 지적 조문에 들어 있어야 한다
    articles = drift[0].article_key
    assert all(f'제{n}조' in articles for n in (15, 16, 17, 18, 19)), articles
    assert drift[0].verdict == 'needs_change'


def test_g4b_missing_duty_articles(conn):
    """G4b: 2022-05 제정판에 법 제21·22조(위법처리·부당이득 환수) 대응 조문이 없다."""
    found = flags(B.analyze(conn, 'conflict_prevention_rule', '2022-05'))
    gaps = {f.law_unit for f in found
            if f.law_name == '공직자의 이해충돌 방지법' and not f.article_key}
    assert any(g.startswith('제21조') for g in gaps), gaps
    assert any(g.startswith('제22조') for g in gaps), gaps


def test_mutation_detects_faked_numbers(conn):
    """변형 시험 (계획서 §4.9): 36개월→24개월, 8세→5세를 잡아낸다."""
    real = B.reg_article_text(conn, 'vacation_rule', '2025-09', '제18조')
    assert '36개월' in real and '만 8세' in real

    def run(text):
        return flags(B.analyze(conn, 'vacation_rule', '2025-09', articles=['제18조'],
                               text_override={'제18조': text}, check_missing=False))

    assert not run(real), '원문 그대로는 지적이 없어야 한다'
    for before, after, token in (('36개월', '24개월', 'period:24개월'),
                                 ('만 8세', '만 5세', 'age:5세이하')):
        hit = run(real.replace(before, after))
        assert hit, f'{before} -> {after} 를 잡아야 한다'
        assert token in hit[0].rationale, hit[0].rationale


def test_renumbered_provision_is_not_a_lag(conn):
    """번호만 같고 내용이 통째로 바뀐 조문은 lag 으로 보지 않는다.

    보안세칙 제42조 ↔ 보안업무규정 제22조②가 음성 55건에서 유일한 헛경보였다(#021).
    옛·새 문구 닮음이 0.03인데 lag 0.011로 간신히 문턱을 넘었다.
    """
    unit, _ = B.law_unit_at('보안업무규정', 22, 0, 2, None, '2026-01-15')
    prev, _ = B.previous_law_text('보안업무규정', 22, 0, 2, None, '2026-01-15')
    assert unit and prev
    assert B.jaccard3(prev, unit.body) < B.SAME_UNIT_MIN

    link = {'reg_id': 'security_rule', 'article_key': '제42조', 'hang': 0,
            'law_name': '보안업무규정', 'jo': 22, 'jo_branch': 0, 'hang_law': 2,
            'ho_law': None, 'relation_type': 'wording', 'method': 'semantic'}
    text = B.reg_article_text(conn, 'security_rule', '2026-01', '제42조')
    assert B.check_link(link, text, '2026-01-15').verdict == 'no_impact'

    # 진짜 사례(제36조 ↔ 제18조)는 옛·새가 같은 규정의 두 모습이라 살아남는다
    now, _ = B.law_unit_at('보안업무규정', 18, 0, None, None, '2021-03-15')
    old, _ = B.previous_law_text('보안업무규정', 18, 0, None, None, '2021-03-15')
    assert B.jaccard3(old, now.body) > B.SAME_UNIT_MIN


def test_pending_law_version_is_used(conn):
    """내규가 법 시행보다 먼저 제정된 경우, 시행 예정 버전과 견준다.

    이것이 없으면 이해충돌 세칙 2022-05판(법 시행 2022-05-19)의 인용 37건이
    모두 '인용이 깨졌다'로 나왔다(#021).
    """
    assert law_json.version_on('공직자의 이해충돌 방지법', '20220515') is None
    version = B.law_version_at('공직자의 이해충돌 방지법', '2022-05-15')
    assert version is not None and version.effective == '20220519'

    found = B.analyze(conn, 'conflict_prevention_rule', '2022-05')
    broken = [f for f in found if '인용이 깨진' in f.rationale]
    assert not broken, [f.law_unit for f in broken]


def test_drifted_terms_are_real_compounds():
    """급증 용어는 **복합명사**다. 글자 n-gram 조각이 섞이면 지적이 쓰레기가 된다(#021)."""
    now = law_json.version_on('보안업무규정', '20210317')
    then = law_json.version_on('보안업무규정', '20160315')
    terms = B.drifted_terms(' '.join(u.body for u in then.units),
                            ' '.join(u.body for u in now.units))
    assert '암호자재취급인가' in terms
    # 예전 글자 n-gram 방식이 뽑던 조각들
    for junk in ('에해당하', '장이정', '해야한다', '이라한다'):
        assert junk not in terms
    # 기관 이름이 든 말은 KIC가 받아쓸 대상이 아니다
    assert not [t for t in terms if '장관' in t or '정보원' in t]


def test_kic_duty_subjects_are_narrow(conn):
    """누락 탐지는 **KIC가 지는 의무**만 본다.

    갈래 C와 같은 넓은 주체 목록('기관의 장')을 쓰면 보안세칙 하나에서 신설 필요가
    40건 나왔다 — 보안업무규정의 의무 주체는 중앙행정기관장·국가정보원장이다(#021).
    """
    missing = B.missing_duties(conn, 'security_rule', '2021-03', '2021-03-15')
    assert len(missing) <= 3, [f.law_unit for f in missing]
    assert '기관의 장' not in B.KIC_DUTY_SUBJECTS
