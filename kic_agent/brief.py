"""일일 브리핑 — 사람이 결정할 것만 모아 보여 준다 (계획서 §4.12).

목적: 파이프라인 [4단계]. 그날 감지한 변화와 판정을 **영향 보고서 / 영향 없음 / 확인 필요**로
     갈라 Markdown + HTML로 낸다. 사람은 이것만 읽고 수정안 채택과 연결 확정을 정한다(계획서 §0).
     **두 flow를 한 브리핑에 담는다** — flow 1(상위법령 변경·제정)과 flow 2(내규 정합성).
사용: `from kic_agent import brief`
      `brief.build(conn, '2024-07-02')` -> Brief
      python -m kic_agent.brief 2024-07-02              하루
      python -m kic_agent.brief 2024-01-01 2024-12-31   구간(내용 있는 날만 쓴다)
입력: data/kic.db, data/law/ (파이프라인이 읽는 것 전부)
출력: analysis/briefings/YYYY-MM-DD.md 와 .html

**'확인 필요'를 묶는 것이 이 모듈의 핵심이다.** 12년 재생에서 `needs_review` 가 **266건** 나온다
(#024). 헛경보는 아니지만 **한 줄씩 늘어놓으면 사람이 읽을 수 없다** — 대부분은 업무분장세칙처럼
'법 전체'를 인용한 연결이 그 법령의 어느 조문이 바뀌어도 걸리는 것이다(#014 한계). 그래서
(규정, 법령) 기준으로 묶어 건수와 대표 이유만 보인다.

담당 부서는 #003이 이사회 회의록에서 가린 것만 쓴다(8개 중 3개). 나머지를 **짐작해 채우지는
않는다** — 틀린 부서로 보내는 것보다 '미확인'이 낫다. 다만 거기서 끝내지 않고 **통할 부서를
함께 적는다**(#036): 내규 제·개정은 전부 준법지원실이 통할한다(업무분장세칙 제33조 제13호).
담당자가 알아야 하는 것은 '우리가 모른다'가 아니라 **어디로 보내느냐**다.
"""
from __future__ import annotations

import html
import sqlite3
from collections import OrderedDict
from dataclasses import dataclass, field

from . import config
from .branches import a_law_change
from .branches.a_law_change import Finding, PathNode
from .detect import changes

# 영향 보고서에 올리는 판정 (사람이 **결정할 것**)
ACTION_VERDICTS = ('needs_change', 'new_article_needed', 'standard_gap')
VERDICT_LABEL = {
    'needs_change': '수정 필요',
    'new_article_needed': '내규 신설 필요',
    'standard_gap': '기준 차이',
    'no_impact': '영향 없음',
    'needs_review': '확인 필요',
}
RELATION_LABEL = a_law_change.RELATION_KO      # 출처는 한 곳 (`branches/a_law_change.py`)

# 연결을 **어떻게 찾았나**. 담당자가 'manual'·'semantic' 을 알 이유가 없다(#041).
METHOD_LABEL = {
    'manual': '담당자 등록', 'explicit': '인용 관계 기반', 'semantic': '유사 문구 검색 기반',
    'delegation': '법령 위임 관계 기반', 'term_drift': '용어 변경 추적',
}


def method_label(m: str) -> str:
    return METHOD_LABEL.get(m, m or '—')


# 갈래 -> flow 이름. 사람에게는 '갈래 A/B/C'가 아니라 'flow 1/2'로 보인다(#031 범위 결정).
FLOW_OF = {'A': 'flow 1', 'C': 'flow 1', 'B': 'flow 2'}
FLOW_WHY = {'A': '상위법령 개정', 'C': '새 법령', 'B': '내규 정합성'}


def flow_of(f: Finding) -> str:
    return FLOW_OF.get(f.branch, '')


def title_of(f: Finding) -> str:
    """브리핑에 쓸 제목 — **어느 문서의 어디인지**를 한 줄로 말한다.

    갈래 C는 가리킬 KIC 조문이 **아직 없는 것이 요점**이다. 그래서 제목에 판정을 되풀이하지 않고
    (`(내규 신설 필요) — 내규 신설 필요`가 됐었다) 계기가 된 **법령 이름**을 쓴다. 같은 날 제정
    법령이 둘 이상이면 제목이 똑같아져 어느 건인지 구분되지 않는다(2021-05-18이 그랬다).
    """
    if not f.reg_id:
        return f'{f.law_name} — 대응 내규 없음'.strip(' —') or '(내규 신설 필요)'
    return f'{reg_name(f.reg_id)} {f.article_key}'.strip() or reg_name(f.reg_id)


def path_of(f: Finding) -> list[PathNode]:
    """근거 경로를 마디 목록으로 (#035). **'왜 이 조문인가'에 대한 답이다.**

    위임 사슬처럼 중간 마디가 있으면 판정이 이미 `f.path` 에 담아 둔다. 직접 인용·문구 차용은
    마디가 둘뿐이라 여기서 필드로 만든다 — 다섯 군데 판정 코드를 고치지 않으려고 그렇게 나눴다.

    갈래 C(새 법령)는 **가리킬 KIC 조문이 아직 없는 것이 요점**이라 끝 마디를 '대응 내규 없음'
    으로 둔다. 빈 마디를 넣으면 화살표가 허공을 가리킨다.
    """
    if f.path:
        return list(f.path)
    law = f'{f.law_name} {f.law_unit}'.strip()
    rel = RELATION_LABEL.get(f.relation_type, f.relation_type)
    if not f.reg_id:
        return [PathNode(law, 'law_changed'), PathNode('대응 내규 없음', 'gap', via=rel)]
    return [PathNode(law, 'law_changed'),
            PathNode(f'{reg_name(f.reg_id)} {f.article_key}'.strip(), 'reg', via=rel)]


def _path_html(f: Finding) -> str:
    """경로 그림 (#035). **순수 HTML/CSS 로 그린다 — 외부 요청 0건을 깨지 않으려고.**

    데모 사이트가 망 없이 열려야 한다는 불변식이 있다(#034, `tests/test_build_site.py`).
    그래서 다이어그램 라이브러리를 쓰지 않는다. 좁은 화면에서는 가로 스크롤로 넘긴다.
    """
    nodes = path_of(f)
    cells = []
    for i, n in enumerate(nodes):
        if i:
            cells.append(f'<span class="pa" title="{_e(n.via)}">→'
                         + (f'<em>{_e(n.via)}</em>' if n.via else '') + '</span>')
        cells.append(f'<span class="pn pn-{_e(n.kind)}">{_e(n.label)}</span>')
    return '<div class="pathbox">' + ''.join(cells) + '</div>'


def _path_line(f: Finding) -> str:
    """Markdown 한 줄짜리 경로. 마디 사이에 **무슨 관계로** 이어졌는지를 화살표 위에 적는다."""
    nodes = path_of(f)
    out = [f'`{nodes[0].label}`']
    for n in nodes[1:]:
        out.append(f'—({n.via})→' if n.via else '→')
        out.append(f'`{n.label}`')
    return ' '.join(out)


def dept_of(reg_id: str) -> str:
    """규정 소관부서. 이사회 회의록으로 확인된 것만 있다 (#003)."""
    return config.REG_DEPT.get(reg_id, '미확인')


def routing_of(reg_id: str) -> str:
    """브리핑에 적을 담당 — **'미확인'에서 끝내지 않는다** (#036).

    담당자가 알아야 하는 것은 '우리가 모른다'가 아니라 **어디로 보내느냐**다. 소관을 몰라도
    내규 제·개정은 전부 준법지원실이 통할하므로(업무분장세칙 제33조 제13호, 2021~2026 동문)
    그쪽으로 보내면 된다. 소관을 **짐작해 채우지는 않는다** — 틀린 부서로 보내는 것보다 낫다.
    """
    dept = dept_of(reg_id)
    if dept != '미확인':
        return dept
    return f'미확인 · 통할 {config.REG_COORDINATOR}'


def reg_name(reg_id: str) -> str:
    return config.REGULATIONS.get(reg_id, {}).get('name', reg_id)


@dataclass
class Brief:
    day: str
    detected: list[str] = field(default_factory=list)     # 감지된 변화 한 줄 요약
    new_laws: list[str] = field(default_factory=list)     # 제정 (flow 1b, 갈래 C 대상)
    reg_changes: list[str] = field(default_factory=list)  # KIC 내규 개정 (flow 2)
    actions: list[Finding] = field(default_factory=list)
    no_impact: list[Finding] = field(default_factory=list)
    reviews: list[Finding] = field(default_factory=list)
    verify_note: str = ''

    @property
    def empty(self) -> bool:
        return not (self.detected or self.new_laws or self.reg_changes or self.actions
                    or self.no_impact or self.reviews)

    def counts(self) -> dict[str, int]:
        return {'감지': len(self.detected) + len(self.new_laws) + len(self.reg_changes),
                '수정 필요 등': len(self.actions),
                '영향 없음': len(self.no_impact),
                '확인 필요': len(self.reviews)}


# ---------- 모으기 ----------

def collect(conn: sqlite3.Connection, day: str,
            findings: list[Finding] | None = None, verify_evidence: bool = True) -> Brief:
    """하루치 판정을 모아 Brief 로 만든다. `findings` 를 주면 그것을 쓴다(재생 결과 재사용)."""
    brief = Brief(day=day)
    for change in changes.promulgated_on(day):
        if change.is_new_law:
            brief.new_laws.append(change.summary())
        else:
            brief.detected.append(change.summary())
    brief.reg_changes = [rc.summary() for rc in changes.reg_revised_on(conn, day)]
    if findings is None:
        from .pipeline import run_day
        from .verify import Report
        rep = Report()
        findings = run_day(day, conn=conn, verify_evidence=verify_evidence, report=rep)
        if rep.quotes:
            brief.verify_note = rep.summary()
    for f in findings:
        if f.verdict in ACTION_VERDICTS:
            brief.actions.append(f)
        elif f.verdict == 'no_impact':
            brief.no_impact.append(f)
        else:
            brief.reviews.append(f)
    # 수정 필요를 먼저, 기한이 이른 것을 먼저
    order = {v: i for i, v in enumerate(ACTION_VERDICTS)}
    brief.actions.sort(key=lambda f: (order.get(f.verdict, 9), f.due_date or '9999',
                                      f.reg_id, f.article_key))
    return brief


def group_reviews(reviews: list[Finding]) -> list[tuple[str, str, int, Finding]]:
    """확인 필요를 (규정, 법령) 으로 묶는다 -> [(규정명, 법령명, 건수, 대표 판정)].

    12년 재생에서 266건이 나오는데 대부분이 '법 전체' 인용 연결이다(#014·#024). 묶지 않으면
    브리핑을 쓸 수 없다. 대표는 확신도가 가장 높은 것으로 둔다.
    """
    buckets: OrderedDict[tuple[str, str], list[Finding]] = OrderedDict()
    for f in reviews:
        buckets.setdefault((f.reg_id, f.law_name), []).append(f)
    out = []
    for (reg_id, law_name), items in buckets.items():
        rep = max(items, key=lambda f: f.confidence)
        out.append((reg_name(reg_id), law_name, len(items), rep))
    out.sort(key=lambda t: -t[2])
    return out


# ---------- Markdown ----------

def _quote_block(label: str, quotes: list[str], limit: int = 2) -> list[str]:
    if not quotes:
        return []
    lines = [f'  - {label}']
    for q in quotes[:limit]:
        text = ' '.join(q.split())
        lines.append(f'    > {text[:400]}' + ('…' if len(text) > 400 else ''))
    if len(quotes) > limit:
        lines.append(f'    > (외 {len(quotes) - limit}건)')
    return lines


def to_markdown(brief: Brief) -> str:
    L = [f'# 일일 브리핑 — {brief.day}', '']
    c = brief.counts()
    L.append('| 감지된 변화 | 수정 필요 등 | 영향 없음 | 확인 필요 |')
    L.append('| --- | --- | --- | --- |')
    L.append(f'| {c["감지"]} | **{c["수정 필요 등"]}** | {c["영향 없음"]} | {c["확인 필요"]} |')
    L.append('')
    if brief.empty:
        L += ['감지된 변화가 없다.', '']
        return '\n'.join(L)

    if brief.detected or brief.new_laws or brief.reg_changes:
        L += ['## 감지된 변화', '']
        for s in brief.detected:
            L.append(f'- **[flow 1]** {s}')
        for s in brief.new_laws:
            L.append(f'- **[flow 1 · 제정]** {s}')
        for s in brief.reg_changes:
            L.append(f'- **[flow 2 · 내규 개정]** {s}')
        L.append('')

    L += ['## 영향 보고서 — 사람이 결정할 것', '']
    if not brief.actions:
        L += ['해당 없음.', '']
    for i, f in enumerate(brief.actions, 1):
        L.append(f'### {i}. {title_of(f)} — **{VERDICT_LABEL.get(f.verdict, f.verdict)}**')
        L.append('')
        L.append(f'- 경로: {flow_of(f)} ({FLOW_WHY.get(f.branch, "")})')
        L.append(f'- 근거 경로: {_path_line(f)}')
        L.append(f'- 상위 규범: {f.law_name} {f.law_unit}')
        L.append(f'- 관계: {RELATION_LABEL.get(f.relation_type, f.relation_type)}'
                 f' / 연결 방법: {method_label(f.link_method)}'
                 f' / 분석 신뢰도 {f.confidence:.2f}')
        L.append(f'- 대응 기한(시행일): **{f.due_date or "미정"}** / 담당: {routing_of(f.reg_id)}')
        L.append(f'- 판정 이유: {f.rationale}')
        # 갈래 A의 `_judge` 는 근거를 [구 문구, 신 문구] 두 개로 넣는다 -> 신구 대조로 보인다
        if len(f.evidence_law) == 2 and not f.evidence_synth:
            L += _quote_block('법령 **구** 문구', f.evidence_law[:1])
            L += _quote_block('법령 **신** 문구', f.evidence_law[1:])
        else:
            L += _quote_block('법령 원문', f.evidence_law)
        L += _quote_block('KIC 원문', f.evidence_reg)
        if f.evidence_synth:
            L.append('  - (근거는 원문 인용이 아니라 별표에서 뽑아낸 금액 요약이다)')
        if f.draft_text:
            L += ['', '**수정안 초안**', '', '```', f.draft_text, '```']
        L.append('')

    if brief.no_impact:
        L += ['## 영향 없음 (근거)', '']
        for f in brief.no_impact:
            L.append(f'- [{flow_of(f)}] {title_of(f)} ← {f.law_name} {f.law_unit}'
                     f' — {f.rationale}')
        L.append('')

    if brief.reviews:
        L += ['## 확인 필요', '',
              f'총 {len(brief.reviews)}건을 (규정, 법령)으로 묶었다.', '',
              '| 규정 | 상위 규범 | 건수 | 대표 이유 |', '| --- | --- | --- | --- |']
        for name, law, n, rep in group_reviews(brief.reviews):
            reason = ' '.join(rep.rationale.split())
            L.append(f'| {name} | {law} | {n} | {reason[:120]} |')
        L.append('')

    if brief.verify_note:
        L += ['---', '', f'근거 검증: {brief.verify_note}', '']
    return '\n'.join(L)


# ---------- HTML ----------

_CSS = """
:root { color-scheme: light dark; --fg:#1a1a1a; --bg:#fff; --mut:#666; --line:#e3e3e3;
        --act:#b3261e; --ok:#1b6b3a; --rev:#8a6100; --box:#f7f7f8; }
@media (prefers-color-scheme: dark) {
  :root { --fg:#e8e8e8; --bg:#17181a; --mut:#a0a0a0; --line:#333;
          --act:#f2b8b5; --ok:#7bd99f; --rev:#e8c468; --box:#202124; } }
* { box-sizing:border-box }
body { margin:0; padding:2rem 1.25rem; background:var(--bg); color:var(--fg);
       font:15px/1.65 system-ui,-apple-system,"Segoe UI","Malgun Gothic",sans-serif;
       max-width:62rem; margin-inline:auto }
h1 { font-size:1.5rem; margin:0 0 .25rem }
h2 { font-size:1.1rem; margin:2rem 0 .75rem; padding-bottom:.3rem;
     border-bottom:1px solid var(--line) }
h3 { font-size:1rem; margin:1.5rem 0 .5rem }
.sub { color:var(--mut); margin:0 0 1.5rem }
.cards { display:flex; flex-wrap:wrap; gap:.6rem; margin:0 0 1.5rem }
.card { flex:1 1 7rem; padding:.7rem .9rem; border:1px solid var(--line);
        border-radius:.5rem; background:var(--box) }
.card b { display:block; font-size:1.4rem; line-height:1.2 }
.card span { color:var(--mut); font-size:.8rem }
.tag { display:inline-block; padding:.08rem .45rem; border-radius:.25rem;
       font-size:.78rem; border:1px solid currentColor }
.act { color:var(--act) } .ok { color:var(--ok) } .rev { color:var(--rev) }
.item { border:1px solid var(--line); border-left:3px solid var(--act);
        border-radius:.4rem; padding:.9rem 1rem; margin:0 0 1rem; background:var(--box) }
/* 근거 경로 그림 (#035). 라이브러리 없이 HTML/CSS 로만 — 외부 요청 0건을 지킨다 */
/* 마디가 길면 **상자 안에서** 가로로 넘긴다 — 페이지가 밀리면 안 된다.
   '부패방지 및 국민권익위원회의 설치와 운영에 관한 법률 제27조 제3항 외 11곳' 은 한 마디가
   503px 다. 375px 휴대폰에서 `overflow-x:visible` 이면 페이지 전체가 가로 스크롤된다.
   넓은 표를 `.tw` 로 감싸는 것과 같은 규칙이다. */
.pathbox { display:flex; align-items:center; flex-wrap:wrap; gap:.3rem; margin:.15rem 0 .35rem;
           overflow-x:auto; max-width:100% }
.pn { padding:.2rem .5rem; border:1px solid var(--line); border-radius:.3rem;
      background:var(--bg); font-size:.86rem; white-space:nowrap }
.pn-law_changed { border-color:var(--act); color:var(--act); font-weight:600 }
.pn-reg { border-color:var(--ok); color:var(--ok); font-weight:600 }
.pn-gap { border-style:dashed; color:var(--mut) }
.pa { color:var(--mut); font-size:.78rem; display:inline-flex; align-items:center; gap:.15rem }
.pa em { font-style:normal }
dl { display:grid; grid-template-columns:max-content 1fr; gap:.2rem .8rem; margin:.5rem 0 }
dt { color:var(--mut); white-space:nowrap } dd { margin:0 }
blockquote { margin:.35rem 0 .35rem .5rem; padding:.4rem .7rem; border-left:2px solid var(--line);
             color:var(--fg); font-size:.92rem; background:var(--bg) }
pre { overflow-x:auto; padding:.7rem .9rem; border:1px solid var(--line);
      border-radius:.4rem; background:var(--bg); font-size:.86rem }
table { border-collapse:collapse; width:100%; font-size:.9rem; display:block;
        overflow-x:auto }
th,td { border:1px solid var(--line); padding:.35rem .6rem; text-align:left;
        vertical-align:top }
th { background:var(--box) }
ul.flat { margin:.3rem 0; padding-left:1.1rem } ul.flat li { margin:.15rem 0 }
footer { margin-top:2.5rem; color:var(--mut); font-size:.85rem;
         border-top:1px solid var(--line); padding-top:.75rem }
"""


def _e(s) -> str:
    return html.escape(str(s or ''))


def _hq(label: str, quotes: list[str], limit: int = 2) -> str:
    if not quotes:
        return ''
    out = [f'<dt>{_e(label)}</dt><dd>']
    for q in quotes[:limit]:
        text = ' '.join(q.split())
        out.append(f'<blockquote>{_e(text[:400])}'
                   f'{"…" if len(text) > 400 else ""}</blockquote>')
    if len(quotes) > limit:
        out.append(f'<p class="sub">(외 {len(quotes) - limit}건)</p>')
    out.append('</dd>')
    return ''.join(out)


def to_html(brief: Brief) -> str:
    c = brief.counts()
    P = [f'<!doctype html><html lang="ko"><head><meta charset="utf-8">',
         '<meta name="viewport" content="width=device-width,initial-scale=1">',
         f'<title>일일 브리핑 {_e(brief.day)} — KIC 규정 개정 영향 분석</title>',
         f'<style>{_CSS}</style></head><body>',
         f'<h1>일일 브리핑 <span class="sub">{_e(brief.day)}</span></h1>',
         '<p class="sub">KIC 규정 개정 영향 분석 에이전트 — 사람은 수정안 채택과 연결 확정만 한다.</p>',
         '<div class="cards">']
    for label, key, cls in (('감지된 변화', '감지', ''), ('수정 필요 등', '수정 필요 등', 'act'),
                            ('영향 없음', '영향 없음', 'ok'), ('확인 필요', '확인 필요', 'rev')):
        P.append(f'<div class="card"><b class="{cls}">{c[key]}</b>'
                 f'<span>{_e(label)}</span></div>')
    P.append('</div>')

    if brief.empty:
        P.append('<p>감지된 변화가 없다.</p></body></html>')
        return ''.join(P)

    if brief.detected or brief.new_laws or brief.reg_changes:
        P.append('<h2>감지된 변화</h2><ul class="flat">')
        for s in brief.detected:
            P.append(f'<li><span class="tag">flow 1</span> {_e(s)}</li>')
        for s in brief.new_laws:
            P.append(f'<li><span class="tag rev">flow 1 · 제정</span> {_e(s)}</li>')
        for s in brief.reg_changes:
            P.append(f'<li><span class="tag rev">flow 2 · 내규 개정</span> {_e(s)}</li>')
        P.append('</ul>')

    P.append('<h2>영향 보고서 — 사람이 결정할 것</h2>')
    if not brief.actions:
        P.append('<p class="sub">해당 없음.</p>')
    for f in brief.actions:
        P.append(f'<div class="item"><h3>{_e(title_of(f))} '
                 f'<span class="tag act">{_e(VERDICT_LABEL.get(f.verdict, f.verdict))}</span>'
                 f'</h3><dl>')
        P.append(f'<dt>경로</dt><dd>{_e(flow_of(f))} '
                 f'<span class="sub">{_e(FLOW_WHY.get(f.branch, ""))}</span></dd>')
        P.append(f'<dt>근거 경로</dt><dd>{_path_html(f)}</dd>')
        P.append(f'<dt>상위 규범</dt><dd>{_e(f.law_name)} {_e(f.law_unit)}</dd>')
        P.append(f'<dt>관계</dt><dd>{_e(RELATION_LABEL.get(f.relation_type, f.relation_type))}'
                 f' · 연결 {_e(method_label(f.link_method))} · 분석 신뢰도 {f.confidence:.2f}</dd>')
        P.append(f'<dt>대응 기한</dt><dd><b>{_e(f.due_date or "미정")}</b>'
                 f' (시행일) · 담당 {_e(routing_of(f.reg_id))}</dd>')
        P.append(f'<dt>판정 이유</dt><dd>{_e(f.rationale)}</dd>')
        if len(f.evidence_law) == 2 and not f.evidence_synth:
            P.append(_hq('법령 구 문구', f.evidence_law[:1]))
            P.append(_hq('법령 신 문구', f.evidence_law[1:]))
        else:
            P.append(_hq('법령 원문', f.evidence_law))
        P.append(_hq('KIC 원문', f.evidence_reg))
        if f.evidence_synth:
            P.append('<dt>참고</dt><dd class="sub">근거는 원문 인용이 아니라 '
                     '별표에서 뽑아낸 금액 요약이다.</dd>')
        P.append('</dl>')
        if f.draft_text:
            P.append(f'<p><b>수정안 초안</b></p><pre>{_e(f.draft_text)}</pre>')
        P.append('</div>')

    if brief.no_impact:
        P.append('<h2>영향 없음 <span class="tag ok">근거</span></h2><ul class="flat">')
        for f in brief.no_impact:
            P.append(f'<li><span class="tag">{_e(flow_of(f))}</span> {_e(title_of(f))} ← '
                     f'{_e(f.law_name)} {_e(f.law_unit)} — {_e(f.rationale)}</li>')
        P.append('</ul>')

    if brief.reviews:
        P.append(f'<h2>확인 필요 <span class="tag rev">{len(brief.reviews)}건</span></h2>'
                 '<p class="sub">(규정, 법령)으로 묶었다.</p>'
                 '<table><thead><tr><th>규정</th><th>상위 규범</th><th>건수</th>'
                 '<th>대표 이유</th></tr></thead><tbody>')
        for name, law, n, rep in group_reviews(brief.reviews):
            reason = ' '.join(rep.rationale.split())
            P.append(f'<tr><td>{_e(name)}</td><td>{_e(law)}</td><td>{n}</td>'
                     f'<td>{_e(reason[:160])}</td></tr>')
        P.append('</tbody></table>')

    if brief.verify_note:
        P.append(f'<footer>근거 검증: {_e(brief.verify_note)}</footer>')
    P.append('</body></html>')
    return ''.join(P)


# ---------- 쓰기 ----------

def build(conn: sqlite3.Connection, day: str, findings: list[Finding] | None = None,
          save: bool = True, force: bool = False) -> Brief:
    """하루치 브리핑을 만들고 `analysis/briefings/` 에 쓴다.

    내용이 없는 날은 **쓰지 않는다**(`force=True` 면 쓴다). 12년 재생에서 변화가 있는 날은
    전체의 일부뿐이라, 빈 파일을 4,400개 만들 이유가 없다.
    """
    brief = collect(conn, day, findings)
    if save and (force or not brief.empty):
        config.BRIEFINGS.mkdir(parents=True, exist_ok=True)
        (config.BRIEFINGS / f'{day}.md').write_text(to_markdown(brief), encoding='utf-8')
        (config.BRIEFINGS / f'{day}.html').write_text(to_html(brief), encoding='utf-8')
    return brief


if __name__ == '__main__':
    import sys

    from .store import db

    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    if not args:
        sys.exit('사용: python -m kic_agent.brief <날짜> [끝일] [--force]\n'
                 '예:   python -m kic_agent.brief 2024-07-02')
    start, end = args[0], (args[1] if len(args) > 1 else args[0])
    force = '--force' in sys.argv
    from .pipeline import _dates
    with db.connect() as conn:
        written = 0
        for day in _dates(start, end):
            brief = build(conn, day, force=force)
            if brief.empty and not force:
                continue
            written += 1
            c = brief.counts()
            config.say(f'[{day}] 감지 {c["감지"]} / 수정 필요 등 {c["수정 필요 등"]} / '
                  f'영향 없음 {c["영향 없음"]} / 확인 필요 {c["확인 필요"]}')
            for f in brief.actions:
                config.say(f'    → [{flow_of(f)}] {title_of(f)} '
                      f'{VERDICT_LABEL.get(f.verdict, f.verdict)} '
                      f'(기한 {f.due_date or "미정"}, 담당 {routing_of(f.reg_id)})')
        config.say(f'\n브리핑 {written}건 → {config.BRIEFINGS}')
