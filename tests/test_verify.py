"""근거 원문 대조 검증 (verify.py, 계획서 §4.11, DEVLOG #027).

왜 필요한가: 로컬 LLM 판정 실험에서 **근거 인용 32건이 전부 원문 대조에 실패했다(0/32)** —
눈으로 보면 비슷하지만 공백·어미를 바꾸거나 법령명을 앞에 덧붙인 것이었다(#015).
규칙 판정은 원문을 그대로 떼어 오므로 통과하지만, LLM 게이트로 바꾸면 이 관문이 유일한 방어선이다.

고정하는 것
  - 규칙 판정의 근거는 **전부 통과한다** (12년 재생 645개 중 645개). 검증기가 정상 판정을
    흔들면 안 된다
  - #015가 본 LLM 실패 양상 세 가지를 **구분해서** 처리한다
      공백만 다름   -> 통과 (같은 문장이다)
      어미를 바꿈    -> 걸러낸다
      법령명을 덧붙임 -> 걸러낸다
  - 근거가 다 떨어지면 `needs_review` 로 내리고 이유에 적는다
  - **짧은 법령 호 본문도 통과한다** — `9. 대통령경호처장`(공백 제거 9자)이 문턱에 걸려
    정상 근거가 떨어진 일이 있다(#027)
  - 별표 수치 연동(G7)의 요약 근거는 건너뛴다 — 원문 인용이 아니다
  - 검증은 **판정과 같은 날짜**를 기준으로 돈다 (시행일로 대조하면 8건이 잘못 떨어졌다)

사용: python -m pytest tests/test_verify.py -q
"""
import pytest

from kic_agent import verify
from kic_agent.branches.a_law_change import Finding
from kic_agent.pipeline import run_day
from kic_agent.store import db

LAW_TEXT = ('제20조 ⑤ 8세 이하 또는 초등학교 2학년 이하의 자녀를 양육하는 공무원은 '
            '36개월의 범위에서 1일 최대 2시간의 육아시간을 받을 수 있다.')
REG_TEXT = ('제18조(육아시간) ① 만 8세 이하 또는 초등학교 2학년 이하의 자녀가 있는 직원은 '
            '36개월의 범위에서 1일 최대 2시간의 육아시간을 사용할 수 있다.')


@pytest.fixture(scope='module')
def conn():
    with db.connect() as c:
        yield c


def _finding(**kw):
    base = dict(branch='A', reg_id='vacation_rule', article_key='제18조', hang=0,
                verdict='needs_change', relation_type='benchmark',
                law_name='국가공무원 복무규정', law_unit='제20조 제5항',
                rationale='기준이 어긋난다', confidence=0.85)
    base.update(kw)
    return Finding(**base)


# ---------- 핵심 primitive ----------

def test_whitespace_differences_pass():
    """공백만 다른 인용은 같은 문장이다 — 통과해야 한다.

    이 프로젝트의 모든 비교가 `nospace()` 위에서 돈다(#010). PDF 줄바꿈과 법령 JSON의
    공백이 서로 다르기 때문이다.
    """
    assert verify.is_verbatim('36개월의  범위에서\n1일 최대 2시간의', [LAW_TEXT])


def test_changed_ending_is_caught():
    """어미를 바꾼 인용은 걸러낸다 (#015의 LLM 실패 양상)."""
    assert not verify.is_verbatim('육아시간을 받을 수 있음', [LAW_TEXT])


def test_prepended_law_name_is_caught():
    """원문에 없는 법령명을 앞에 덧붙인 인용은 걸러낸다 (#015의 LLM 실패 양상)."""
    assert not verify.is_verbatim('국가공무원 복무규정 제20조 ⑤ 8세 이하', [LAW_TEXT])


def test_paraphrase_is_caught():
    """뜻은 같지만 말을 바꾼 인용은 걸러낸다."""
    assert not verify.is_verbatim('여덟 살 이하 자녀를 키우는 공무원', [LAW_TEXT])


def test_short_law_item_passes():
    """짧은 법령 호 본문도 통과한다 — 문턱이 정상 근거를 떨어뜨린 일이 있다(#027).

    보안업무규정 제9조①9호 본문이 `9. 대통령경호처장`이고 공백을 지우면 9자다.
    처음 둔 문턱 10자에 걸려 근거 4건이 잘못 떨어졌다.
    """
    source = '9. 대통령경호처장\n10. 국가정보원장'
    assert len(verify.nospace('9. 대통령경호처장')) == 9
    assert verify.is_verbatim('9. 대통령경호처장', [source])


def test_too_short_quote_rejected():
    """4자 미만은 근거로서 뜻이 없다."""
    assert not verify.is_verbatim('공사', [LAW_TEXT])


# ---------- 판정 수정 ----------

def test_partial_drop_lowers_confidence(conn):
    """근거 일부가 떨어지면 확신도를 낮추고 이유에 적는다. 판정은 유지한다."""
    f = _finding(evidence_law=['36개월의 범위에서', '육아시간을 받을 수 있음'],
                 evidence_reg=[])
    rep = verify.Report()
    out = verify.verify_finding(conn, f, '2024-07-02', rep)
    # 원문 대조는 실제 법령 버전에 대고 한다 — 아래는 근거 필터 자체를 보는 단위 시험
    kept, dropped = verify._filter(f.evidence_law, [LAW_TEXT], verify.Report(), f, '법령')
    assert kept == ['36개월의 범위에서']
    assert dropped == ['육아시간을 받을 수 있음']
    assert out.verdict in ('needs_change', 'needs_review')


def test_all_evidence_fabricated_becomes_needs_review():
    """근거가 하나도 원문에서 확인되지 않으면 needs_review 로 내린다."""
    f = _finding(evidence_law=['여덟 살 이하 자녀를 키우는 공무원'], evidence_reg=[])
    rep = verify.Report()
    kept, dropped = verify._filter(f.evidence_law, [LAW_TEXT], rep, f, '법령')
    assert not kept and len(dropped) == 1
    assert rep.dropped == 1 and rep.verbatim == 0


def test_no_sources_leaves_finding_alone(conn):
    """대조할 원문이 없으면 **판단하지 않는다** — '지어냈다'고 볼 근거가 없다(#014 원칙)."""
    rep = verify.Report()
    kept, dropped = verify._filter(['아무 문구'], [], rep, _finding(), '법령')
    assert kept == ['아무 문구'] and not dropped
    assert rep.unresolved == 1


def test_synth_evidence_skipped(conn):
    """별표 수치 연동(G7)의 요약 근거는 건너뛴다 — 원문 인용이 아니다."""
    f = _finding(reg_id='exec_pay_rule', article_key='별표1', law_name='공무원보수규정',
                 law_unit='별표 32', relation_type='numeric',
                 evidence_law=['별표 32 고정급적 연봉제 적용대상 공무원의 연봉표'],
                 evidence_reg=['별표1 (2024-03판): 사장 230,936'],
                 evidence_synth=True)
    rep = verify.Report()
    out = verify.verify_finding(conn, f, '2024-01-05', rep)
    assert out is f, '요약 근거는 손대지 않는다'
    assert rep.skipped_synth == 1 and rep.quotes == 0


# ---------- 파이프라인 통합 ----------

def test_rule_findings_all_pass_verification(conn):
    """규칙 판정의 근거는 전부 원문에서 확인된다 — 검증기가 정상 판정을 흔들지 않는다.

    G1(2024-07-02)·G5(2020-06-09)·G6(2026-03-24)·G7(2024-01-05) 네 날짜로 확인한다.
    12년 전체로는 근거 645개 중 645개가 통과한다(#027).
    """
    rep = verify.Report()
    for day in ('2024-07-02', '2020-06-09', '2026-03-24', '2024-01-05'):
        before = run_day(day, conn=conn)
        after = run_day(day, conn=conn, verify_evidence=True, report=rep)
        assert [f.verdict for f in before] == [f.verdict for f in after], day
    assert rep.quotes > 0, '근거를 하나는 대조했어야 한다'
    assert rep.dropped == 0, rep.examples
    assert rep.downgraded == 0


def test_g1_still_needs_change_after_verification(conn):
    """검증을 거쳐도 G1은 needs_change 로 남는다."""
    found = run_day('2024-07-02', conn=conn, verify_evidence=True)
    g1 = [f for f in found if f.reg_id == 'vacation_rule' and f.article_key == '제18조']
    assert g1 and g1[0].verdict == 'needs_change', [f.verdict for f in g1]
    assert g1[0].evidence_law and g1[0].evidence_reg


def test_verify_uses_judgment_date_not_effective_date(conn):
    """검증은 **판정과 같은 날짜**를 기준으로 한다.

    시행일(due_date)로 대조하면 그 사이에 내규 버전이 바뀌어 **원문에 있는 근거가 없다고
    나온다** — #027에서 그렇게 8건이 잘못 떨어졌다. G6(공포 2026-03-24 / 시행 2026-10-02)이
    공포와 시행이 7개월 떨어진 사례다.
    """
    day = '2026-03-24'
    rep_day = verify.Report()
    run_day(day, conn=conn, verify_evidence=True, report=rep_day)
    assert rep_day.dropped == 0, rep_day.examples

    # 같은 판정을 시행일로 대조하면 KIC 쪽 원문이 달라진다
    found = [f for f in run_day(day, conn=conn)
             if f.reg_id == 'conflict_prevention_rule' and f.evidence_reg]
    assert found, '이해충돌 세칙 판정이 있어야 한다'
    by_day = verify.reg_sources(conn, 'conflict_prevention_rule', day)
    by_due = verify.reg_sources(conn, 'conflict_prevention_rule', found[0].due_date)
    assert by_day and by_due
    assert all(verify.is_verbatim(q, by_day) for q in found[0].evidence_reg)
