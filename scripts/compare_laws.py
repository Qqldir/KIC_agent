#!/usr/bin/env python3
"""
상위 법령 조문 변경 ↔ KIC 내규 조문 변경 대조 (#004)

목적: 내규의 각 개정이 '상위 법령 개정을 따라간 것'인지 판정할 근거를 만든다.
  - 날짜 근접: 법령 조문이 바뀐 시행일 → 그 뒤 KIC 내규가 바뀐 날짜까지의 시차
  - 문구 일치: KIC 조문 문구가 법령 문구와 개정 전보다 개정 후에 더 비슷해졌나 (문자 3-gram 겹침)
사용: python3 scripts/compare_laws.py     (KIC_agent 폴더에서)
입력: data/law/ (fetch_law.py), analysis/revision_detail.json (revision_diff.py), data/<규정>/*.pdf
출력: analysis/law_link.md
대조 쌍(PAIRS)은 지금은 사람이 정한다. 에이전트가 이 짝을 스스로 찾게 만드는 것이 본 개발의 핵심이고, 이 표는 그 정답지 초안이다.
"""
import csv, json, re, sys
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
import revision_diff as rd

# (KIC 폴더, KIC 조문 제목에 든 말, 법령명, 법령 조문 번호, 항 번호(없으면 None), 법령 쪽 찾을 말)
PAIRS = [
    ('vacation_rule', '육아시간', '국가공무원 복무규정', '20', '⑤', '육아시간'),
    ('vacation_rule', '모성보호', '국가공무원 복무규정', '20', '④', '모성보호시간'),
    ('security_rule', '취급인가 대상', '보안업무규정', None, None, '암호자재취급'),
    ('conflict_prevention_rule', '사적이해관계자의 범위', '공직자의 이해충돌 방지법', '2', None, '사적이해관계자'),
    ('conflict_prevention_rule', '위법한 직무처리', '공직자의 이해충돌 방지법', None, None, '위법한 직무처리'),
    ('conflict_prevention_rule', '부당이득', '공직자의 이해충돌 방지법', None, None, '부당이득'),
    ('inner_control_stand', '목적', '한국투자공사법', '26', None, '내부통제기준'),
]

def unit_text(a, hang=None):
    parts = [a.get('조문내용', '')] if hang is None else []
    hs = a.get('항', [])
    hs = hs if isinstance(hs, list) else [hs]
    for h in hs:
        if hang and not str(h.get('항번호', '')).startswith(hang):
            continue
        parts.append(h.get('항내용', ''))
        ho = h.get('호', [])
        for x in (ho if isinstance(ho, list) else [ho]):
            parts.append(x.get('호내용', ''))
            mo = x.get('목', [])
            for y in (mo if isinstance(mo, list) else [mo]):
                parts.append(y.get('목내용', '') if isinstance(y, dict) else '')
    t = ' '.join(p if isinstance(p, str) else ' '.join(map(str, p)) for p in parts)
    return re.sub(r'\s+', ' ', t).strip()

def law_versions(name):
    rows = [r for r in csv.DictReader(open(ROOT / 'data/law/index.csv', encoding='utf-8-sig')) if r['law'] == name]
    for r in sorted(rows, key=lambda r: r['effective']):
        d = json.loads((ROOT / 'data/law' / re.sub(r'\s+', '', name) / r['file']).read_text(encoding='utf-8'))['법령']
        arts = d.get('조문', {}).get('조문단위', [])
        yield r['effective'], [a for a in (arts if isinstance(arts, list) else [arts]) if a.get('조문여부', '조문') != '전문']

def law_unit_timeline(name, jo, hang, kw):
    """버전마다 대상 조문(또는 키워드가 든 조문들) 문구 -> 바뀐 시행일 목록"""
    tl, prev = [], None
    for ef, arts in law_versions(name):
        if jo:
            sel = [a for a in arts if str(a.get('조문번호')) == jo and a.get('조문가지번호') in (None, '', '0', '00')]
        else:
            sel = [a for a in arts if kw in json.dumps(a, ensure_ascii=False)]
        text = ' | '.join(unit_text(a, hang) for a in sel)
        if text != prev:
            tags = sorted(set(re.findall(r'<(?:개정|신설)\s*([^>]+)>', text)))
            tl.append({'effective': ef, 'text': text, 'has_kw': kw in text, 'tags': tags})
            prev = text
    return tl

def grams(s, n=3):
    s = re.sub(r'\s+|<[^>]*>', '', s)
    return {s[i:i + n] for i in range(len(s) - n + 1)}

def sim(a, b):
    A, B = grams(a), grams(b)
    return len(A & B) / len(A) if A else 0.0     # KIC 문구 중 법령 문구와 겹치는 비율

def kic_exact_dates(folder):
    """KIC 버전 파일 머리말의 '개정(N) YYYY. M. D' 중 마지막 날짜 = 그 버전의 개정일"""
    out = {}
    for f in (ROOT / 'data' / folder).glob('*.pdf'):
        full = ' '.join(rd.pdf_lines(f))
        ds = re.findall(r'개\s*정\s*\(\s*(\d+)\s*\)\s*(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})?', full)
        if ds:
            n, y, m, d = max(ds, key=lambda x: int(x[0]))
            out[rd.version_date(f.name)] = f'{y}-{int(m):02d}-{int(d or 1):02d}'
    return out

def main():
    detail = json.load(open(ROOT / 'analysis/revision_detail.json', encoding='utf-8'))
    md = ['# 상위 법령 조문 변경 ↔ KIC 내규 조문 변경 대조', '',
          '- 법령 쪽: 버전별 전문(법제처 API)에서 대상 조문 문구가 바뀐 시행일. 괄호 안은 조문에 붙은 <개정·신설> 표시.',
          '- KIC 쪽: 이웃 버전 비교(revision_diff.py)에서 해당 조문이 바뀐 버전. 개정일은 PDF 머리말의 마지막 개정 날짜.',
          '- 문구 일치: KIC 조문 문구의 3글자 조각 중 같은 시기 법령 문구와 겹치는 비율(개정 전 → 개정 후).', '']
    exact = {}
    for folder, kic_kw, law, jo, hang, kw in PAIRS:
        if folder not in exact:
            exact[folder] = kic_exact_dates(folder)
        tl = law_unit_timeline(law, jo, hang, kw)
        label = f'{law} ' + (f'제{jo}조' if jo else f"'{kw}' 포함 조문") + (f' {hang}' if hang else '')
        md += [f'## {folder} 「{kic_kw}」 ↔ {label}', '', '**법령 쪽 변경 (2015년 이후 시행 버전 기준)**', '']
        md += [f"- {t['effective']}: {'키워드 있음' if t['has_kw'] else '키워드 없음'}"
               + (f" (표시: {', '.join(t['tags'][-3:])})" if t['tags'] else '') for t in tl] or ['- 해당 조문을 찾지 못함']
        md += ['', '**KIC 쪽 변경과 시차·문구 일치**', '']
        hits = 0
        for pair in detail.get(folder, []):
            items = [('신설', x['new'], '', x['title']) for x in pair['added'] if kic_kw in x['title']] + \
                    [('변경', x['new'], x['old'], x['title']) for x in pair['modified'] if kic_kw in x['title'] and not x.get('minor')]
            for kind, new, old, title in items:
                hits += 1
                kdate = exact[folder].get(pair['new'], pair['new'])
                before = [t for t in tl if t['effective'] <= kdate.replace('-', '')]
                law_now = before[-1] if before else None
                prev_kic = next((p['new'] for p in detail[folder] if p['new'] < pair['new']), None)
                cand = [t for t in tl if t['effective'] <= kdate.replace('-', '') and t['effective'] > exact[folder].get(pair['old'], pair['old']).replace('-', '')]
                lag = ''
                if cand:
                    from datetime import date
                    e = cand[-1]['effective']; k = kdate
                    lag = (date(int(k[:4]), int(k[5:7]), int(k[8:10])) - date(int(e[:4]), int(e[4:6]), int(e[6:8]))).days
                s_old = sim(old, law_now['text']) if (old and law_now) else None
                s_new = sim(new, law_now['text']) if law_now else None
                md.append(f"- KIC {pair['old']} → {pair['new']} (개정일 {kdate}) {kind} 「{title}」: "
                          + (f"직전 구간(이전 KIC 개정 ~ 이번 개정)에 법령 변경 {len(cand)}건, 가장 가까운 것 {cand[-1]['effective']} → 시차 {lag}일" if cand
                             else '직전 구간에 법령 변경 없음')
                          + (f"; 문구 일치 {s_old:.0%} → {s_new:.0%}" if s_old is not None else (f"; 문구 일치(개정 후) {s_new:.0%}" if s_new is not None else '')))
                md.append(f"  - KIC 개정 후: {new[:150]}")
                if law_now:
                    md.append(f"  - 법령({law_now['effective']} 시행): {law_now['text'][:150]}")
        if not hits:
            md.append('- 받아 둔 버전 범위에서 이 조문의 실질 변경 없음')
        md.append('')
    (ROOT / 'analysis/law_link.md').write_text('\n'.join(md), encoding='utf-8')
    print('\n'.join(md))

if __name__ == '__main__':
    main()
