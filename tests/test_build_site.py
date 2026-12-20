"""데모 사이트 생성 테스트 (B12, #034).

**생성기를 실제로 돌린다.** 이미 만들어 둔 `site/` 를 읽어 확인하면 아무것도 검증하지 못한다 —
#030·#032·#033에서 세 번 겪은 함정이다. 그래서 브리핑을 임시 폴더에 새로 써 넣고
`build_site.build()` 를 부른 뒤, 그 결과물만 본다.

지키려는 것:
  1. 브리핑 요약표·제목을 제대로 읽어 목록 행을 만든다
  2. **외부 요청 0건** — 정적 호스팅에 올려도 망 없이 열려야 한다 (발표장 와이파이를 믿지 않는다)
  3. 브리핑 낱장에 되돌아가는 길(네비)이 붙는다
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

import build_site  # noqa: E402
from kic_agent import config  # noqa: E402

BRIEF_MD = """# 일일 브리핑 — 2024-07-02

| 감지된 변화 | 수정 필요 등 | 영향 없음 | 확인 필요 |
| --- | --- | --- | --- |
| 2 | **1** | 2 | 0 |

## 영향 보고서 — 사람이 결정할 것

### 1. 휴가세칙 제18조 — **수정 필요**

- 경로: flow 1 (상위법령 개정)
"""

BRIEF_HTML = '<!doctype html><html><head><title>t</title></head><body><h1>브리핑</h1></body></html>'


@pytest.fixture()
def site(tmp_path, monkeypatch):
    """브리핑을 임시 폴더에 심고, 산출물도 임시 폴더로 보낸다 (진짜 site/ 를 건드리지 않게)."""
    briefs = tmp_path / 'briefings'
    briefs.mkdir()
    (briefs / '2024-07-02.md').write_text(BRIEF_MD, encoding='utf-8')
    (briefs / '2024-07-02.html').write_text(BRIEF_HTML, encoding='utf-8')
    out = tmp_path / 'site'
    monkeypatch.setattr(config, 'BRIEFINGS', briefs)
    monkeypatch.setattr(build_site, 'SITE', out)
    build_site.build()
    return out


def test_브리핑_요약표를_읽는다(site, monkeypatch):
    row = build_site.briefing_rows()[0]
    assert (row['day'], row['detected'], row['action']) == ('2024-07-02', 2, 1)
    assert row['none'] == 2 and row['review'] == 0


def test_브리핑_제목과_경로를_읽는다(site):
    row = build_site.briefing_rows()[0]
    assert ('휴가세칙 제18조', '수정 필요') in row['heads']
    assert row['flows'] == ['flow 1']


def test_세_쪽이_생긴다(site):
    assert (site / 'index.html').exists()
    assert (site / 'briefings' / 'index.html').exists()
    assert (site / 'briefings' / '2024-07-02.html').exists()


def test_목록이_낱장으로_이어진다(site):
    listing = (site / 'briefings' / 'index.html').read_text(encoding='utf-8')
    assert 'href="2024-07-02.html"' in listing
    assert '휴가세칙 제18조' in listing


def test_낱장에_되돌아가는_길이_붙는다(site):
    page = (site / 'briefings' / '2024-07-02.html').read_text(encoding='utf-8')
    assert '브리핑 목록' in page
    assert '<h1>브리핑</h1>' in page          # 원래 내용은 그대로 둔다


def test_대시보드에_실제_숫자가_들어간다(site):
    index = (site / 'index.html').read_text(encoding='utf-8')
    assert '휴가세칙 제18조' in index          # 조치 목록에 올라온다
    assert '2024-07-02' in index


@pytest.mark.parametrize('rel', ['index.html', 'briefings/index.html',
                                 'briefings/2024-07-02.html'])
def test_외부_요청이_없다(site, rel):
    """망이 끊겨도 열려야 한다 — src/href 에 http(s) 주소가 있으면 안 된다."""
    html = (site / rel).read_text(encoding='utf-8')
    assert not re.findall(r'(?:src|href)\s*=\s*["\']https?://', html)


def test_브리핑이_없어도_죽지_않는다(tmp_path, monkeypatch):
    """조용한 날만 이어져도 사이트는 만들어져야 한다 (빈 목록이 정상이다)."""
    empty = tmp_path / 'none'
    empty.mkdir()
    out = tmp_path / 'site2'
    monkeypatch.setattr(config, 'BRIEFINGS', empty)
    monkeypatch.setattr(build_site, 'SITE', out)
    assert build_site.build() >= 2
    assert '일일 브리핑' in (out / 'index.html').read_text(encoding='utf-8')


def test_요약표가_없는_파일은_건너뛴다(tmp_path, monkeypatch):
    bad = tmp_path / 'bad'
    bad.mkdir()
    (bad / '2024-01-01.md').write_text('# 머리말만 있고 표가 없다\n', encoding='utf-8')
    monkeypatch.setattr(config, 'BRIEFINGS', bad)
    assert build_site.briefing_rows() == []
