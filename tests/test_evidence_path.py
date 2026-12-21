"""근거 경로 — '왜 이 조문인가'를 사슬로 보여 준다 (T5, #035).

#017이 이것을 **'비용 대비 효과 1위'** 로 꼽았다. 준법감시 담당자가 지적을 받고 가장 먼저 묻는
것이 "그게 왜 우리 조문이냐"이고, 지금까지 그 답이 **이유 문장 안에 글로만** 들어 있었다.

고정하려는 것:
  1. 직접 인용은 두 마디([법령]→[내규])가 필드에서 만들어진다
  2. **위임 사슬은 중간 마디가 보인다** — 이게 그래프를 쓴 값어치다
  3. 같은 조문이 **두 번 나오지 않는다** (#035에서 이유 문장이 실제로 그랬다)
  4. 갈래 C는 끝 마디가 '대응 내규 없음' — 가리킬 KIC 조문이 없는 것이 요점이다
  5. HTML 그림에 **외부 요청이 없다** (데모 사이트 불변식, #034)
"""
from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import brief, config  # noqa: E402
from kic_agent.branches import a_law_change as A  # noqa: E402
from kic_agent.branches.a_law_change import Finding, PathNode  # noqa: E402
from kic_agent.detect.changes import LawChange, UnitChange  # noqa: E402
from kic_agent.store import db  # noqa: E402


@pytest.fixture(scope='module')
def conn():
    if not config.DB_PATH.exists():
        pytest.skip('data/kic.db 가 없다')
    c = db.connect()
    c.row_factory = sqlite3.Row
    yield c
    c.close()


class _Ver:
    """`_indirect` 가 보는 것은 공포일·시행일뿐이라 그만 흉내 낸다."""
    promulgated = '20181204'
    effective = '20181204'


def _deleg_findings(conn, jo: int = 4):
    """한국투자공사법 시행령 제N조가 바뀐 상황을 만들어 `_indirect` 를 돌린다.

    달력에서 그런 날을 찾는 대신 변경을 **직접 만든다** — 12년 재생에 그 조문이 바뀐 날이
    들어 있지 않아서, 날짜로 돌리면 이 경로를 한 번도 지나가지 않는다.
    """
    change = LawChange(
        law_name='한국투자공사법 시행령', law_id='009989', old=None, new=_Ver(),
        units=[UnitChange(kind='modified', key=(jo, 0, 0, 0),
                          label=f'제{jo}조', jo_title='전문가 위촉 등')])
    return A._indirect(conn, change, '2018-12-04', set())


def test_위임_사슬에_중간_마디가_보인다(conn):
    found = _deleg_findings(conn)
    assert found, '한국투자공사법 시행령 제4조로 간접 영향이 나와야 한다'
    f = next(f for f in found if f.reg_id == 'entrusted_asset_valu_rule')
    nodes = brief.path_of(f)
    assert len(nodes) >= 3, f'중간 마디가 있어야 한다: {[n.label for n in nodes]}'
    assert nodes[0].kind == 'law_changed' and '시행령 제4조' in nodes[0].label
    assert nodes[-1].kind == 'reg' and '제8조' in nodes[-1].label
    assert any('한국투자공사법 제12조' == n.label for n in nodes[1:-1]), \
        [n.label for n in nodes]


def test_중간_마디에_위임이라고_적힌다(conn):
    f = next(f for f in _deleg_findings(conn) if f.reg_id == 'entrusted_asset_valu_rule')
    mid = brief.path_of(f)[1]
    assert '위임' in mid.via, mid.via


def test_같은_조문이_두_번_나오지_않는다(conn):
    """#035 이전에는 이유 문장이 `한국투자공사법 제12조(시행령) -> 한국투자공사법 제12조를
    인용` 으로 **같은 조문을 두 번** 찍었다. route 의 마지막 홉이 곧 via 노드이기 때문이다."""
    f = next(f for f in _deleg_findings(conn) if f.reg_id == 'entrusted_asset_valu_rule')
    labels = [n.label for n in brief.path_of(f)]
    assert len(labels) == len(set(labels)), labels
    assert f.rationale.count('한국투자공사법 제12조') == 1, f.rationale


def test_이유_문장에_규정_이름이_들어간다(conn):
    """`KIC 제8조는` 이라고만 적으면 **어느 내규인지 알 수 없다**."""
    f = next(f for f in _deleg_findings(conn) if f.reg_id == 'entrusted_asset_valu_rule')
    assert '위탁자산' in f.rationale, f.rationale


def _direct(**kw) -> Finding:
    base = dict(branch='A', reg_id='vacation_rule', article_key='제18조', hang=0,
                verdict='needs_change', relation_type='benchmark',
                law_name='국가공무원 복무규정', law_unit='제20조 제5항', rationale='')
    base.update(kw)
    return Finding(**base)


def test_직접_인용은_두_마디로_만들어진다():
    nodes = brief.path_of(_direct())
    assert [n.kind for n in nodes] == ['law_changed', 'reg']
    assert nodes[0].label == '국가공무원 복무규정 제20조 제5항'
    assert nodes[1].label == '휴가세칙 제18조'
    assert nodes[1].via == '준용·벤치마크'


def test_갈래_C는_끝_마디가_대응_내규_없음():
    """가리킬 KIC 조문이 **아직 없는 것이 요점**이다. 빈 마디면 화살표가 허공을 가리킨다."""
    nodes = brief.path_of(_direct(reg_id='', article_key='', verdict='new_article_needed'))
    assert nodes[-1].kind == 'gap' and nodes[-1].label == '대응 내규 없음'


def test_판정이_담아_둔_경로를_덮어쓰지_않는다():
    given = [PathNode('가', 'law_changed'), PathNode('나', 'law', via='위임(시행령)'),
             PathNode('다', 'reg', via='문구 차용')]
    assert [n.label for n in brief.path_of(_direct(path=given))] == ['가', '나', '다']


def test_마크다운_한_줄에_관계가_화살표_위에_붙는다():
    line = brief._path_line(_direct())
    assert '`국가공무원 복무규정 제20조 제5항`' in line
    assert '—(준용·벤치마크)→' in line


def test_HTML_그림에_외부_요청이_없다():
    """데모 사이트는 망 없이 열려야 한다(#034). 다이어그램 라이브러리를 쓰면 깨진다."""
    html = brief._path_html(_direct())
    assert not re.findall(r'(?:src|href)\s*=\s*["\']https?://', html)
    assert 'pathbox' in html and 'pn-reg' in html


def test_HTML_이_이스케이프된다():
    html = brief._path_html(_direct(law_name='<script>alert(1)</script>'))
    assert '<script>' not in html and '&lt;script&gt;' in html


def test_브리핑_본문에_근거_경로가_실린다(conn):
    """렌더러를 직접 부르지 않고 **브리핑을 통째로 만들어** 확인한다 (#033의 교훈)."""
    b = brief.Brief(day='2024-07-02', actions=[_direct()])
    md, html = brief.to_markdown(b), brief.to_html(b)
    assert '- 근거 경로:' in md
    assert '—(준용·벤치마크)→' in md
    assert '<dt>근거 경로</dt>' in html
    assert 'class="pathbox"' in html


def test_경로_상자가_제_안에서_가로로_넘긴다():
    """긴 마디 하나가 **페이지 전체를 가로로 밀면 안 된다** (휴대폰, T3 점검에서 발견).

    '부패방지 및 국민권익위원회의 설치와 운영에 관한 법률 제27조 제3항 외 11곳' 은 한 마디가
    **503px** 다. 375px 화면에서 `overflow-x:visible` 이면 페이지가 통째로 밀린다 —
    넓은 표를 `.tw` 로 감싸는 것과 같은 규칙으로 상자 안에서만 넘기게 한다.
    """
    css = brief._CSS
    box = [b for b in css.split('}') if '.pathbox' in b]
    assert box, '.pathbox 규칙이 없다'
    assert 'overflow-x:auto' in box[0].replace(' ', ''), box[0]
    assert 'max-width:100%' in box[0].replace(' ', ''), box[0]
