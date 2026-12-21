"""일일 브리핑 (brief.py, 계획서 §4.12, DEVLOG #028).

브리핑은 **사람이 읽는 산출물**이고 본선 데모 화면의 입력이다. 그래서 '내용이 맞는가'만이
아니라 '읽을 수 있는가'까지 고정한다.

고정하는 것
  - 판정을 **영향 보고서 / 영향 없음 / 확인 필요** 세 칸으로 가른다
  - G1(2024-07-02): 신구 대조 · 수정안 초안 · 대응 기한 · 담당 부서가 모두 들어간다
  - G7(2024-01-05): 별표 요약 근거임을 **명시한다** (원문 인용이 아니다)
  - **확인 필요를 (규정, 법령)으로 묶는다** — 12년 재생 266건을 한 줄씩 늘어놓으면 못 읽는다
  - 담당 부서는 #003이 확인한 것만 쓰고 모르면 '미확인'
  - 조사가 맞는다 (`제5항이`, `한국투자공사법을`) — 브리핑에 그대로 실리는 문장이다
  - HTML은 **외부 요청 없이** 혼자 열린다
  - 변화가 없는 날은 파일을 쓰지 않는다

사용: python -m pytest tests/test_brief.py -q
"""
import re

import pytest

from kic_agent import brief, config
from kic_agent.branches.a_law_change import Finding
from kic_agent.link import norms
from kic_agent.store import db


@pytest.fixture(scope='module')
def conn():
    with db.connect() as c:
        yield c


@pytest.fixture(scope='module')
def g1(conn):
    return brief.collect(conn, '2024-07-02')


@pytest.fixture(scope='module')
def g7(conn):
    return brief.collect(conn, '2024-01-05')


# ---------- 조사 ----------

@pytest.mark.parametrize('word,pair,expected', [
    ('제5항', '이가', '제5항이'),        # 종성 ㅇ
    ('제20조', '이가', '제20조가'),      # 종성 없음
    ('제6호', '은는', '제6호는'),
    ('한국투자공사법', '을를', '한국투자공사법을'),
    ('공공기관의 운영에 관한 법률', '을를', '공공기관의 운영에 관한 법률을'),
    ('별표 32', '이가', '별표 32가'),    # 숫자 '2' -> '이' 로 읽어 종성 없음
    ('별표 31', '이가', '별표 31이'),    # 숫자 '1' -> '일' 로 읽어 종성 ㄹ
])
def test_josa(word, pair, expected):
    """판정 이유가 브리핑에 그대로 실리므로 조사가 어긋나면 눈에 띈다(#028)."""
    assert norms.josa(word, pair) == expected


def test_briefing_particles_are_correct(g1):
    """브리핑 본문에 `제5항가`·`법률를` 같은 조사 오류가 없다."""
    md = brief.to_markdown(g1)
    assert '제5항가' not in md and '법률를' not in md
    assert '제5항이' in md


# ---------- 갈라 담기 ----------

def test_verdicts_are_split(g1):
    """G1 날짜: 수정 필요 1건 + 영향 없음 2건."""
    assert len(g1.actions) == 1, [f.verdict for f in g1.actions]
    assert g1.actions[0].verdict == 'needs_change'
    assert g1.actions[0].reg_id == 'vacation_rule'
    assert g1.actions[0].article_key == '제18조'
    assert len(g1.no_impact) == 2


def test_detected_changes_listed(g1):
    """감지된 변화가 요약으로 들어간다."""
    assert any('국가공무원 복무규정' in s for s in g1.detected)


# ---------- 영향 보고서 내용 ----------

def test_action_report_has_everything(g1):
    """조문·판정·근거·신구 대조·수정안·기한·담당이 모두 들어간다 (계획서 §4.12)."""
    md = brief.to_markdown(g1)
    assert '휴가세칙 제18조' in md and '**수정 필요**' in md
    assert '국가공무원 복무규정 제20조 제5항' in md
    assert '법령 **구** 문구' in md and '법령 **신** 문구' in md
    assert '5세 이하' in md and '8세 이하' in md      # 신구가 실제로 보인다
    assert 'KIC 원문' in md
    assert '수정안 초안' in md and '24개월 → 36개월' in md
    assert '**2024-07-02**' in md                     # 대응 기한
    assert '담당: 미확인' in md                        # 휴가세칙 부서는 #003에 없다


def test_no_impact_has_reason(g1):
    """영향 없음은 **근거 한 줄**과 함께 적는다 (브리핑의 '영향 없음(근거)' 칸)."""
    md = brief.to_markdown(g1)
    assert '## 영향 없음 (근거)' in md
    assert '자구 정비뿐이다' in md or '그대로다' in md


def test_annex_evidence_marked_as_summary(g7):
    """G7: 근거가 원문 인용이 아니라 별표에서 뽑아낸 금액 요약임을 밝힌다."""
    assert g7.actions and g7.actions[0].evidence_synth
    md = brief.to_markdown(g7)
    assert '원문 인용이 아니라' in md
    assert '225,744' in md and '231,388' in md        # 수정안 금액


# ---------- 확인 필요 묶기 ----------

def test_reviews_are_grouped(conn):
    """확인 필요를 (규정, 법령)으로 묶는다 — 묶지 않으면 브리핑을 못 읽는다(#014·#024).

    2020-06-09(공사법 타법개정, 66개 단위 변경)은 확인 필요가 14건 나오는데
    업무분장세칙의 '법 전체' 인용이 대부분이다.
    """
    b = brief.collect(conn, '2020-06-09')
    assert len(b.reviews) > 5, len(b.reviews)
    groups = brief.group_reviews(b.reviews)
    assert len(groups) < len(b.reviews), (len(groups), len(b.reviews))
    assert sum(n for _, _, n, _ in groups) == len(b.reviews)
    # 건수가 많은 묶음이 먼저 온다
    assert [n for _, _, n, _ in groups] == sorted((n for _, _, n, _ in groups), reverse=True)
    md = brief.to_markdown(b)
    assert '(규정, 법령)으로 묶었다' in md
    assert f'총 {len(b.reviews)}건' in md


# ---------- 담당 부서 ----------

def test_dept_routing():
    """#003이 회의록에서 확인한 것만 쓰고, 모르면 '미확인'으로 적는다."""
    assert brief.dept_of('inner_control_stand') == '준법지원실'
    assert brief.dept_of('conflict_prevention_rule') == '준법지원실'
    assert brief.dept_of('organization_rule') == '경영기획실'
    # 세칙급은 이사회에 올라오지 않아 회의록으로 추적할 수 없다(#003)
    assert brief.dept_of('vacation_rule') == '미확인'
    assert brief.dept_of('security_rule') == '미확인'


# ---------- HTML ----------

def test_html_is_self_contained(g1):
    """외부 요청이 없어야 혼자 열린다 — 데모 화면이 네트워크 없이 떠야 한다."""
    h = brief.to_html(g1)
    assert h.startswith('<!doctype html>') and h.rstrip().endswith('</html>')
    assert not re.search(r'(src|href)\s*=\s*["\']https?://', h)
    assert '<style>' in h          # CSS 를 안에 담는다
    assert '휴가세칙' in h and '수정안 초안' in h


def test_html_escapes_text():
    """판정 이유에 꺾쇠가 들어가도 HTML 이 깨지지 않는다 (`<개정 2024.7.2>` 가 흔하다)."""
    f = Finding(branch='A', reg_id='vacation_rule', article_key='제18조', hang=0,
                verdict='needs_change', relation_type='benchmark',
                law_name='국가공무원 복무규정', law_unit='제20조 제5항',
                rationale='<개정 2024.7.2> & "따옴표"', confidence=0.8,
                evidence_law=['① <신설>'], due_date='2024-07-02')
    h = brief.to_html(brief.Brief(day='2024-07-02', actions=[f]))
    assert '&lt;개정 2024.7.2&gt;' in h
    assert '<개정' not in h


# ---------- 빈 날 ----------

def test_empty_day_writes_nothing(conn, tmp_path, monkeypatch):
    """변화가 없는 날은 파일을 쓰지 않는다 — 12년이면 빈 파일이 4,000개 넘는다."""
    monkeypatch.setattr(config, 'BRIEFINGS', tmp_path)
    b = brief.build(conn, '2024-07-04')      # 공포 없는 날
    assert b.empty
    assert not list(tmp_path.glob('*')), [p.name for p in tmp_path.glob('*')]


def test_build_writes_both_formats(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'BRIEFINGS', tmp_path)
    brief.build(conn, '2024-07-02')
    assert (tmp_path / '2024-07-02.md').exists()
    assert (tmp_path / '2024-07-02.html').exists()


# ---------- 담당 라우팅 (#036) ----------

def test_소관을_아는_규정은_그대로_나온다():
    assert brief.routing_of('inner_control_stand') == '준법지원실'
    assert brief.routing_of('organization_rule') == '경영기획실'


def test_소관을_모르면_통할_부서를_함께_적는다():
    """'미확인'에서 끝내면 담당자가 **어디로 보낼지 모른다**. 통할은 틀릴 수 없는 정보다."""
    out = brief.routing_of('vacation_rule')
    assert '미확인' in out and '준법지원실' in out and '통할' in out


def test_갈래_C도_통할_부서로_간다():
    """새 내규를 만들어야 하는 건도 제정 통할은 준법지원실이다."""
    assert '준법지원실' in brief.routing_of('')


def test_소관을_짐작해_채우지_않았다():
    """업무분장세칙으로 자동 생성하려 했으나 **소관 표시가 아니라 업무 주제**였다(#036).

    '위탁자산'은 5개 부서에 나오고 임원보수규정·휴가세칙은 아예 안 나온다. 그래서 소관은
    이사회 회의록으로 확인된 3개 그대로여야 한다 — 늘어났다면 짐작으로 채운 것이다.
    """
    assert len(config.REG_DEPT) == 3, config.REG_DEPT
    for reg_id in ('vacation_rule', 'exec_pay_rule', 'security_rule',
                   'entrusted_asset_valu_rule', 'work_assign_rule'):
        assert reg_id not in config.REG_DEPT


def test_통할_근거가_업무분장세칙_원문과_맞는다():
    """**근거를 원문에 대 본다**(작업 규칙). 조 번호는 판마다 밀리므로 문구로 확인한다."""
    from kic_agent.parse.regulation_pdf import parse
    pdfs = sorted(config.DATA.glob('work_assign_rule/*.pdf'))
    if not pdfs:
        pytest.skip('업무분장세칙 PDF 가 없다')
    arts = parse(str(pdfs[-1]))['articles']
    hit = [a for a in arts.values() if config.REG_COORDINATOR in a['title']]
    assert hit, f'{config.REG_COORDINATOR} 조문을 못 찾았다'
    assert '내규(서식포함)의 제정' in hit[0]['text'], hit[0]['text'][:200]
