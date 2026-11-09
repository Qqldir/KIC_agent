#!/usr/bin/env python3
"""해외 경제제재가 KIC 내규를 바꿨는지 백테스트 (#019).

목적: 미국 행정명령·OFAC 제재(E.O. 14024/14114)가 내규 **조문**을 바꾼 사례가 있는지 확인한다.
     사용자 가설: '행정명령은 일시적이라 내규 개정까지 끌어내기 어렵다'.
사용: python scripts/backtest_sanctions.py
입력: data/<규정폴더>/*.pdf (받아 둔 8개 규정 54개 버전), data/kic.db(연결 DB)
출력: analysis/sanctions_backtest.md

세 단계로 본다.
  1 제재 어휘가 버전별로 어떻게 늘고 줄었나 (세어 보기)
  2 걸린 어휘가 **정말 해외 제재 맥락인가** (원문 대조) — 세어 보기만 하면 틀린다.
    '제재'는 한국 내규에서 대개 **내부 징계**를 뜻한다.
  3 제재 환경이 가장 격렬했던 시기에 그 규정이 개정되기는 했나 (머리말 개정 이력)
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import config  # noqa: E402
from kic_agent.parse.regulation_pdf import parse, pdf_lines, version_date  # noqa: E402
from kic_agent.store import db  # noqa: E402

# 해외 경제제재·수출통제·AML 관련 어휘. 사람이 고른 목록이다(한계).
TERMS = ['제재', '자금세탁', '테러', 'OFAC', '수출통제', '전략물자', '금융제재', '거래제한',
         '투자제한', '유엔', '국제연합', '안전보장이사회', 'FATF', '고위험', '거래상대방',
         '신원확인', '외국환', '해외', '행정명령', '러시아', '블랙리스트', '금지국가',
         '적격성', '네거티브', '배제', 'ESG', '지속가능', '책임투자']

# 제재 환경의 주요 시점. 이 날짜들을 내규 개정일과 대조한다.
EVENTS = [
    ('2021-04-15', 'E.O. 14024 서명 (러시아 유해 해외활동 제재)'),
    ('2022-02-24', '러시아 우크라이나 침공 — 대러 제재 개시'),
    ('2023-12-22', 'E.O. 14114 서명 (E.O. 14024 개정, FFI 2차 제재 확대)'),
    ('2024-06-12', 'OFAC 군산복합기반 확대 해석 시행 (FAQ 1181)'),
]

REV = re.compile(r'(제\s*정|개\s*정)\s*(?:\(\s*(\d+)\s*\))?\s*(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})')


def term_table(reg_id: str):
    rows = []
    for ver, pdf in sorted((version_date(p.name), p)
                           for p in (config.DATA / reg_id).glob('*.pdf') if version_date(p.name)):
        r = parse(pdf)
        full = ' '.join(a['text'] for a in r['articles'].values()) + ' ' + r['annex'] + ' ' + r['buchik']
        rows.append((ver, {t: full.count(t) for t in TERMS if t in full}, len(r['articles'])))
    return rows


def contexts(reg_id: str, pdf_name: str, window: int = 80):
    """용어가 쓰인 맥락. 해외 제재인지 내부 징계인지 가리는 근거."""
    r = parse(config.DATA / reg_id / pdf_name)
    out = []
    for key in r['order']:
        art = r['articles'][key]
        for t in TERMS:
            for m in re.finditer(re.escape(t), art['text']):
                s, e = max(0, m.start() - window), min(len(art['text']), m.end() + window)
                out.append((key, art['title'], t, art['text'][s:e]))
    return out


def revision_history(reg_id: str):
    """머리말 개정 이력 -> [(차수, 'YYYY-MM-DD')]."""
    pdfs = sorted((version_date(p.name), p) for p in (config.DATA / reg_id).glob('*.pdf')
                  if version_date(p.name))
    if not pdfs:
        return []
    head = ' '.join(pdf_lines(pdfs[-1][1])[:60])
    out = []
    for m in REV.finditer(head):
        no = int(m.group(2)) if m.group(2) else 0
        out.append((no, f'{int(m.group(3)):04d}-{int(m.group(4)):02d}-{int(m.group(5)):02d}'))
    return sorted(set(out))


def gap_covering_events(history):
    """개정 이력에서 제재 주요 시점을 통째로 품은 공백 구간을 찾는다."""
    gaps = []
    for (n1, d1), (n2, d2) in zip(history, history[1:]):
        inside = [(d, why) for d, why in EVENTS if d1 < d < d2]
        if inside:
            gaps.append((d1, d2, n1, n2, inside))
    return gaps


def main():
    lines = ['# 해외 제재가 KIC 내규를 바꿨는가 — 백테스트 (#019)', '',
             '대상: OFAC FAQ 1181 = E.O. 14024(2021-04-15) + E.O. 14114(2023-12-22) 개정,',
             '2024-06-12 군산복합기반 확대 해석. 외국 금융기관의 2차 제재 위험.', '',
             '## 1. 제재 어휘 출현 (버전별)', '']
    for reg_id in sorted(config.REGULATIONS):
        rows = term_table(reg_id)
        allterms = sorted({t for _, h, _ in rows for t in h})
        name = config.REGULATIONS[reg_id]['name']
        if not allterms:
            lines.append(f'- **{name}**: 해당 어휘 0건')
            continue
        lines += ['', f'### {name}', '',
                  '| 버전 | 조문 | ' + ' | '.join(allterms) + ' |',
                  '| --- | --- | ' + ' | '.join('---' for _ in allterms) + ' |']
        lines += [f'| {ver} | {n} | ' + ' | '.join(str(h.get(t, 0)) for t in allterms) + ' |'
                  for ver, h, n in rows]

    lines += ['', '## 2. 걸린 어휘가 정말 해외 제재인가 (원문 대조)', '']
    for reg_id, pdf_name in (('inner_control_stand', '내부통제기준 (2026년 9월 개정).pdf'),
                             ('work_assign_rule', '업무분장세칙 (2025년도 4월 개정).pdf')):
        lines += [f'### {config.REGULATIONS[reg_id]["name"]}', '']
        for key, title, term, text in contexts(reg_id, pdf_name):
            lines.append(f"- `{key}({title})` **{term}** — …{text.strip()}…")
        lines.append('')

    lines += ['## 3. 제재 환경이 격렬했던 시기에 개정되기는 했나', '']
    for reg_id in sorted(config.REGULATIONS):
        history = revision_history(reg_id)
        if not history:
            continue
        name = config.REGULATIONS[reg_id]['name']
        gaps = gap_covering_events(history)
        if not gaps:
            lines.append(f'- **{name}**: 제재 주요 시점을 품은 개정 공백 없음 '
                         f'(개정 {len(history)}차)')
            continue
        for d1, d2, n1, n2, inside in gaps:
            years = (int(d2[:4]) - int(d1[:4])) * 12 + int(d2[5:7]) - int(d1[5:7])
            lines.append(f'- **{name}**: 개정({n1}) {d1} → 개정({n2}) {d2} '
                         f'= **{years // 12}년 {years % 12}개월 공백**')
            for d, why in inside:
                lines.append(f'    - 그 사이에 {d} {why}')

    lines += ['', '## 4. 연결 DB에 제재 관련 법령 연결이 있나', '']
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT reg_id, article_key, law_name, jo, method FROM links WHERE "
            "law_name LIKE '%외국환%' OR law_name LIKE '%대외무역%' OR law_name LIKE '%테러%' "
            "OR law_name LIKE '%자금세탁%' OR law_name LIKE '%특정 금융거래%'").fetchall()
    if rows:
        lines += [f"- {r['reg_id']} {r['article_key']} → {r['law_name']} 제{r['jo']}조 "
                  f"[{r['method']}]" for r in rows]
    else:
        lines.append('- **0건.** 외국환거래법·대외무역법·테러자금금지법·특정금융거래정보법 어느 것도 '
                     'KIC 내규 조문과 연결돼 있지 않다.')

    path = config.ANALYSIS / 'sanctions_backtest.md'
    path.write_text('\n'.join(lines), encoding='utf-8')
    print(f'{len(lines)}줄 -> {path}')
    for l in lines:
        if l.startswith('- **') and '공백' in l:
            print('  ' + l)


if __name__ == '__main__':
    main()
