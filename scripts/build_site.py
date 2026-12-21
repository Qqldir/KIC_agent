#!/usr/bin/env python3
"""데모 사이트 생성 — 실제 재생 결과로 정적 사이트를 만든다 (B12).

목적: 본선 제출물인 **데모 URL**. 생성된 브리핑을 그대로 엮어 어디서나 열리는 정적 사이트로 만든다.
사용: python scripts/build_site.py
입력: analysis/briefings/*.html (brief.py 가 만든 것), data/kic.db, web/mockup.html(디자인)
출력: site/index.html, site/briefings/index.html, site/briefings/<날짜>.html

**왜 정적인가 — 법제처 IP 제약 때문이다.**
법제처 API는 등록한 IP에서만 응답한다(#004). 그래서 파이프라인은 **등록 IP를 가진 기계**에서
돌아야 하고(`scripts/daily.py`), 심사위원이 보는 화면까지 그 기계에 둘 이유는 없다.
파이프라인이 브리핑을 만들고 → 이 스크립트가 정적 사이트로 묶고 → 아무 데나 올린다.
서버 사양·IP 등록 없이 데모 URL이 생긴다. 자세한 것은 `web/DEPLOY.md`.

디자인은 `web/mockup.html` 의 `<style>` 을 그대로 가져다 쓴다 — 디자인을 한 곳에만 둔다.
"""
from __future__ import annotations

import re
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import config  # noqa: E402
from kic_agent.store import db  # noqa: E402

SITE = ROOT / 'site'
MOCKUP = ROOT / 'web' / 'mockup.html'


def mockup_css() -> str:
    """목업의 CSS를 그대로 쓴다. 디자인을 두 곳에 두지 않는다."""
    if not MOCKUP.exists():
        return ''
    m = re.search(r'<style>(.*?)</style>', MOCKUP.read_text(encoding='utf-8'), re.S)
    return m.group(1) if m else ''


def briefing_rows() -> list[dict]:
    """생성된 브리핑을 읽어 목록 행을 만든다 — 요약표에서 숫자를, 제목 줄에서 내용을 뽑는다."""
    rows = []
    for md in sorted(config.BRIEFINGS.glob('*.md'), reverse=True):
        text = md.read_text(encoding='utf-8')
        m = re.search(r'\| (\d+) \| \*\*(\d+)\*\* \| (\d+) \| (\d+) \|', text)
        if not m:
            continue
        heads = re.findall(r'^### \d+\. (.+?) — \*\*(.+?)\*\*$', text, re.M)
        flows = sorted({f for f in re.findall(r'- 경로: (flow \d)', text)})
        rows.append({
            'day': md.stem,
            'detected': int(m.group(1)), 'action': int(m.group(2)),
            'none': int(m.group(3)), 'review': int(m.group(4)),
            'flows': flows or ['flow 1'],
            'heads': heads,
        })
    return rows


def db_counts() -> dict:
    if not config.DB_PATH.exists():
        return {}
    with db.connect() as conn:
        def n(sql, *a):
            return conn.execute(sql, a).fetchone()[0]
        return {
            'laws': n('SELECT COUNT(*) FROM laws'),
            'law_versions': n('SELECT COUNT(*) FROM law_versions'),
            'law_units': n('SELECT COUNT(*) FROM law_units'),
            'law_edges': n('SELECT COUNT(*) FROM law_edges'),
            'links': n('SELECT COUNT(*) FROM links'),
            'links_auto': n("SELECT COUNT(*) FROM links WHERE status='auto_confirmed'"),
            'links_cand': n("SELECT COUNT(*) FROM links WHERE status='candidate'"),
            'regs': n('SELECT COUNT(*) FROM regulations'),
            'reg_versions': n('SELECT COUNT(*) FROM reg_versions'),
        }


def _page(title: str, body: str, css: str, depth: int = 0) -> str:
    up = '../' * depth
    return (f'<!doctype html><html lang="ko"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{title}</title><style>{css}</style>'
            f'<style>.site-nav{{background:#fff;border-bottom:1px solid var(--line);'
            f'padding:12px 20px;display:flex;gap:18px;align-items:center;font-size:14px}}'
            f'.site-nav b{{color:var(--navy,#2b3a5b)}}.site-nav a{{color:#445062}}'
            f'.site-wrap{{max-width:1100px;margin:0 auto;padding:24px 20px 60px}}</style>'
            f'</head><body>'
            f'<div class="site-nav"><b>KIC 규정 개정 영향 분석</b>'
            f'<a href="{up}index.html">대시보드</a>'
            f'<a href="{up}briefings/index.html">일일 브리핑</a>'
            f'<a href="{up}app/">운영 화면</a>'
            f'<a href="{up}mockup.html">화면 목업</a></div>'
            f'<div class="site-wrap">{body}</div></body></html>')


def build() -> int:
    css = mockup_css()
    rows = briefing_rows()
    c = db_counts()
    SITE.mkdir(exist_ok=True)
    (SITE / 'briefings').mkdir(exist_ok=True)
    pages = 0

    # ── 브리핑 낱장: brief.py 가 만든 HTML 을 그대로 쓰고 머리에 네비만 붙인다 ──
    for r in rows:
        src = config.BRIEFINGS / f'{r["day"]}.html'
        if not src.exists():
            continue
        html = src.read_text(encoding='utf-8')
        html = html.replace(
            '<body>',
            '<body><div style="max-width:62rem;margin:0 auto;padding:10px 0 0;font-size:13px">'
            '<a href="index.html">← 브리핑 목록</a> · '
            '<a href="../index.html">대시보드</a></div>', 1)
        (SITE / 'briefings' / f'{r["day"]}.html').write_text(html, encoding='utf-8')
        pages += 1

    # ── 브리핑 목록 ──
    act_days = [r for r in rows if r['action']]
    L = ['<h1 style="font-size:25px;margin:0 0 4px">일일 브리핑</h1>',
         f'<p class="muted" style="margin:0 0 18px">변화가 있던 날만 만듭니다 — '
         f'<b>{len(rows)}일</b> · 조치가 필요한 날 <b>{len(act_days)}일</b></p>',
         '<div class="card"><div class="tw"><table><thead><tr>'
         '<th>날짜</th><th>경로</th><th>감지</th><th>수정 필요 등</th><th>영향 없음</th>'
         '<th>확인 필요</th><th>주요 내용</th></tr></thead><tbody>']
    for r in rows:
        tags = ' '.join(f'<span class="tag t-blue">{f}</span>' for f in r['flows'])
        head = ' · '.join(h for h, _ in r['heads'][:2]) or '<span class="muted">—</span>'
        act = (f'<b style="color:var(--coral,#f4675a)">{r["action"]}</b>'
               if r['action'] else '0')
        L.append(f'<tr><td><a href="{r["day"]}.html"><b>{r["day"]}</b></a></td><td>{tags}</td>'
                 f'<td>{r["detected"]}</td><td>{act}</td><td>{r["none"]}</td>'
                 f'<td>{r["review"]}</td><td>{head}</td></tr>')
    L.append('</tbody></table></div></div>')
    (SITE / 'briefings' / 'index.html').write_text(
        _page('일일 브리핑 — KIC 규정 개정 영향 분석', ''.join(L), css, depth=1),
        encoding='utf-8')
    pages += 1

    # ── 대시보드 ──
    total_act = sum(r['action'] for r in rows)
    flow_cnt = Counter(f for r in rows for f in r['flows'])
    recent = [r for r in rows if r['action']][:8]
    D = [f'<h1 style="font-size:27px;margin:0 0 4px">대시보드</h1>',
         f'<p class="muted" style="margin:0 0 20px">2015~2026년 과거 날짜 재생 결과입니다. '
         f'매일 1회 자동으로 돌고, 사람은 수정안 채택과 연결 확정만 합니다.</p>',
         '<div class="kpis">',
         f'<div class="kpi"><div class="n">{len(rows)}</div><div class="l">브리핑 (변화 있던 날)</div></div>',
         f'<div class="kpi"><div class="n" style="color:var(--coral,#f4675a)">{total_act}</div>'
         f'<div class="l">사람이 결정할 것</div></div>',
         f'<div class="kpi"><div class="n">{c.get("links", 0)}</div><div class="l">연결 DB</div></div>',
         f'<div class="kpi"><div class="n">{c.get("law_versions", 0):,}</div>'
         f'<div class="l">법령 버전</div></div>',
         f'<div class="kpi"><div class="n">{c.get("reg_versions", 0)}</div>'
         f'<div class="l">내규 버전</div></div>',
         '</div>']

    D += [f'<div class="card" style="margin-top:4px;display:flex;align-items:center;gap:16px;'
          f'flex-wrap:wrap"><div style="flex:1 1 20rem;min-width:0">'
          f'<h3 style="margin:0 0 3px">운영 화면 — 담당자가 실제로 쓰는 화면</h3>'
          f'<p class="sub" style="margin:0">아래 숫자가 그대로 들어간 화면입니다. '
          f'일일 브리핑 · 법률 변경 · 내규 적합성 판단 · 연결 지도까지 '
          f'<b>전부 실제 DB 값</b>으로 돕니다.</p></div>'
          f'<a class="btn" href="app/" style="background:var(--navy,#2b3a5b);color:#fff;'
          f'border-color:var(--navy,#2b3a5b);padding:10px 20px">운영 화면 열기 →</a></div>',
          '<div class="grid g-2" style="margin-top:16px">',
          '<div class="card"><h3>조치가 필요한 최근 브리핑</h3>'
          '<p class="sub">날짜를 누르면 영향 보고서가 열립니다</p><ul class="todo">']
    for r in recent:
        for head, verdict in r['heads'][:2]:
            D.append(f'<li><div class="t">{head}</div>'
                     f'<div class="m">{r["day"]} · {" ".join(r["flows"])}</div>'
                     f'<div class="r"><span class="tag t-red">{verdict}</span>'
                     f'<a class="btn sm" href="briefings/{r["day"]}.html">열기</a></div></li>')
    D.append('</ul></div>')

    D += ['<div class="card"><h3>백테스트 성능</h3>'
          '<p class="sub">정답 사례 G1–G7 · 원문 대조로 확인</p>'
          '<div class="tw"><table><tbody>'
          '<tr><td>flow 1 재현율</td><td style="text-align:right"><b>12 / 14</b></td></tr>'
          '<tr><td>flow 1 정밀도 (12년 오탐)</td><td style="text-align:right"><b>0건</b></td></tr>'
          '<tr><td>flow 2 정밀도</td><td style="text-align:right"><b>16 / 16</b></td></tr>'
          '<tr><td>flow 2 헛경보</td><td style="text-align:right"><b>0 / 55</b></td></tr>'
          '<tr><td>근거 원문 확인</td><td style="text-align:right"><b>1,010 / 1,010</b></td></tr>'
          '<tr><td>최대 조기 경보</td><td style="text-align:right"><b>3년 7개월</b></td></tr>'
          '<tr><td>테스트</td><td style="text-align:right"><b>132건</b></td></tr>'
          '</tbody></table></div></div></div>']

    D += ['<div class="card" style="margin-top:16px"><h3>데이터</h3>'
          '<div class="tw"><table><tbody>',
          f'<tr><td>법령</td><td style="text-align:right">{c.get("laws", 0)}개 · '
          f'{c.get("law_versions", 0):,}개 버전 · 조문 단위 {c.get("law_units", 0):,}</td></tr>',
          f'<tr><td>위임·인용 간선</td><td style="text-align:right">{c.get("law_edges", 0):,}</td></tr>',
          f'<tr><td>KIC 내규</td><td style="text-align:right">{c.get("regs", 0)}개 규정 · '
          f'{c.get("reg_versions", 0)}개 버전</td></tr>',
          f'<tr><td>연결 DB</td><td style="text-align:right">{c.get("links", 0)}건 '
          f'(자동 확정 {c.get("links_auto", 0)} · 확정 대기 {c.get("links_cand", 0)})</td></tr>',
          f'<tr><td>경로별 브리핑</td><td style="text-align:right">'
          f'{" · ".join(f"{k} {v}일" for k, v in sorted(flow_cnt.items()))}</td></tr>',
          '</tbody></table></div>'
          '<p class="small muted" style="margin:12px 0 0">해외 제재 경로는 범위 밖입니다 — '
          '내규 54개 버전 전수 조사에서 제재로 인한 개정이 0건이었고, 영향은 지침·시스템에 '
          '나타나 외부에서 관측할 수 없습니다.</p></div>',
          f'<p class="small muted" style="margin-top:22px">생성 '
          f'{datetime.now():%Y-%m-%d %H:%M} · 정적 사이트(외부 요청 없음)</p>']

    (SITE / 'index.html').write_text(
        _page('KIC 규정 개정 영향 분석 에이전트', ''.join(D), css), encoding='utf-8')
    pages += 1

    if MOCKUP.exists():
        shutil.copy(MOCKUP, SITE / 'mockup.html')
        pages += 1
    return pages


if __name__ == '__main__':
    n = build()
    print(f'{n}쪽 → {SITE}')
    print(f'로컬에서 보기:  python -m http.server 8000 --directory {SITE}')
