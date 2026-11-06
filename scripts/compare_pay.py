#!/usr/bin/env python3
"""
공무원보수규정 [별표 32] 차관 연봉 ↔ KIC 임원보수규정 [별표1] 사장 기본연봉 연도별 대조 (#004)

목적: 임원보수규정 별표1 주석 "사장은 매년 정무직공무원(차관) 연봉과 연계하여 조정"이 실제로 지켜졌는지,
      상위 규범 개정일과 내규 개정일 사이의 시차는 얼마인지 숫자로 확인한다. 백테스트 정답 쌍 1호 세트.
사용: python3 scripts/compare_pay.py   (KIC_agent 폴더에서)
입력: data/law/index.csv, data/law/공무원보수규정/*.json (fetch_law.py 결과), data/exec_pay_rule/*.pdf
출력: analysis/pay_link.md, analysis/pay_link.csv
"""
import csv, json, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import revision_diff as rd

def b32_text(path):
    d = json.loads(path.read_text(encoding='utf-8'))['법령']
    for u in d['별표']['별표단위']:
        if u.get('별표번호') == '0032' and u.get('별표가지번호') == '00':
            c = u.get('별표내용')
            return c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
    return ''

def amount_after(text, label):
    """표 텍스트에서 label이 든 칸 바로 오른쪽 금액 (예: '차관 및' → 141,143)"""
    m = re.search(label + r'[^│┃]*[│┃]\s*([\d,]{5,9})', text)
    return int(m.group(1).replace(',', '')) if m else None

def main():
    rows = [r for r in csv.DictReader(open(ROOT / 'data/law/index.csv', encoding='utf-8-sig')) if r['law'] == '공무원보수규정']
    # 1) 공무원보수규정 버전별 차관·장관 연봉 → 값이 바뀐 시점만 남긴다
    series, prev = [], None
    for r in sorted(rows, key=lambda r: r['effective']):
        t = b32_text(ROOT / 'data/law/공무원보수규정' / r['file'])
        vice, minister = amount_after(t, '차관 및'), amount_after(t, '장관 및')
        stamp = re.search(r'<개정\s*([\d.\s]+)>', t)
        if vice and vice != prev:
            series.append({'effective': r['effective'], 'vice': vice, 'minister': minister,
                           'table_revised': stamp.group(1).strip() if stamp else ''})
            prev = vice
    # 2) KIC 사장 기본연봉 (임원보수규정 버전별 별표1)
    kic = []
    for f in sorted((ROOT / 'data/exec_pay_rule').glob('*.pdf'), key=lambda f: rd.version_date(f.name)):
        p = rd.parse(f)
        m = re.findall(r'(\d{3},\d{3})', p['annex'])
        sb = [x for x in p['buchik_items'] if '소급' in x or '시행' in x]
        last = sb[-1] if sb else ''
        eff = re.search(r'(\d{4})년\s*(\d{1,2})월\s*(\d{1,2})일', last)
        kic.append({'version': rd.version_date(f.name), 'ceo': int(m[0].replace(',', '')) if m else None,
                    'buchik_effective': f'{eff.group(1)}-{int(eff.group(2)):02d}-{int(eff.group(3)):02d}' if eff else ''})
    # 3) 연도별 대조: 그 해에 처음 적용되는 값 기준
    def year_value(items, key, datekey):
        out = {}
        for it in items:
            y = it[datekey][:4]
            out.setdefault(y, it[key])          # 그 해 첫 값
        return out
    vice_y = {}
    for s in series:                              # 1월 1일 시행분이 그 해 연봉
        vice_y[s['effective'][:4]] = vice_y.get(s['effective'][:4]) or s['vice']
    ceo_y = {}
    for k in kic:
        if k['ceo'] and k['buchik_effective']:
            ceo_y[k['buchik_effective'][:4]] = k['ceo']
    years = sorted(set(vice_y) & set(ceo_y))
    out, lines = [], []
    for i, y in enumerate(years):
        rv = rc = None
        if i and years[i - 1] == str(int(y) - 1):
            rv = vice_y[y] / vice_y[years[i - 1]] - 1
            rc = ceo_y[y] / ceo_y[years[i - 1]] - 1
        out.append({'year': y, 'vice_annual_k': vice_y[y], 'kic_ceo_annual_k': ceo_y[y],
                    'vice_change_pct': round(rv * 100, 2) if rv is not None else '',
                    'kic_change_pct': round(rc * 100, 2) if rc is not None else '',
                    'gap_pp': round((rc - rv) * 100, 2) if rv is not None else '',
                    'ratio_kic_to_vice': round(ceo_y[y] / vice_y[y], 4)})
    with open(ROOT / 'analysis/pay_link.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=list(out[0].keys())); w.writeheader(); w.writerows(out)
    md = ['# 공무원보수규정 [별표 32] 차관 연봉 ↔ KIC 임원보수규정 [별표1] 사장 기본연봉', '',
          '## 차관 연봉이 바뀐 시점 (공무원보수규정 시행일 기준)', '',
          '| 시행일 | 차관 연봉(천원) | 장관 연봉(천원) | 별표 개정 표시 |', '| --- | --- | --- | --- |']
    md += [f"| {s['effective']} | {s['vice']:,} | {s['minister']:,} | {s['table_revised']} |" for s in series]
    md += ['', '## KIC 임원보수규정 버전별 사장 기본연봉', '', '| 버전(ALIO) | 사장 기본연봉(천원) | 최신 부칙 시행일 |', '| --- | --- | --- |']
    md += [f"| {k['version']} | {k['ceo']:,} | {k['buchik_effective']} |" for k in kic if k['ceo']]
    md += ['', '## 연도별 대조', '', '| 연도 | 차관(천원) | KIC 사장(천원) | 차관 인상률 | KIC 인상률 | 차이(%p) | KIC/차관 배율 |',
           '| --- | --- | --- | --- | --- | --- | --- |']
    md += [f"| {o['year']} | {o['vice_annual_k']:,} | {o['kic_ceo_annual_k']:,} | {o['vice_change_pct']} | {o['kic_change_pct']} | {o['gap_pp']} | {o['ratio_kic_to_vice']} |" for o in out]
    (ROOT / 'analysis/pay_link.md').write_text('\n'.join(md), encoding='utf-8')
    print('\n'.join(md))

if __name__ == '__main__':
    main()
