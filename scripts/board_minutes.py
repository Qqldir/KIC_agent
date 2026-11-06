#!/usr/bin/env python3
"""
KIC 이사회 회의록 PDF -> 안건 목록 + 규정 개정 안건과 내규 버전 날짜 대조

목적: 회의록에는 개정 '사유'가 거의 없다(#003). 대신 (1) 규정이 언제 의결됐는지, (2) 어느 부서 소관인지,
      (3) 한 안건에 어떤 규정들이 묶여 함께 개정됐는지를 뽑아, 내규 버전 날짜를 검증하고 개정 묶음을 찾는다.

사용: python3 scripts/board_minutes.py data/Board_minutes data analysis
출력: analysis/board_agenda.csv           회의별 안건 전체 (일자, 구분, 안건명, 소관부서, 주요내용)
      analysis/board_regulation_match.md  규정 개정 안건 ↔ 받아 둔 내규 버전 날짜 대조
"""
import re, sys, csv, subprocess, unicodedata
from pathlib import Path

# 규정 이름 -> data/ 폴더 이름 (받아 둔 것만)
REG_FOLDERS = {'내부통제기준': 'inner_control_stand', '직제규정': 'organization_rule', '업무분장세칙': 'work_assign_rule',
               '휴가세칙': 'vacation_rule', '보안세칙': 'security_rule', '임원보수규정': 'exec_pay_rule',
               '위탁자산평가세칙': 'entrusted_asset_valu_rule', '이해충돌방지제도운영세칙': 'conflict_prevention_rule'}
REG_NAME = re.compile(r'([가-힣·]+(?:\s[가-힣·]+){0,4}?\s?(?:규정|세칙|기준|강령|규칙|지침))')
DEPTS = re.compile(r'([가-힣A-Za-z0-9 ]{2,12}(?:실|팀|부문|TF))은')
AGENDA = re.compile(r'^(심의|보고)안건\s*제\s*(\d+)\s*호\s*:?\s*(.*)$')
DATE = re.compile(r'(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})')

def text(p):
    out = subprocess.run(['pdftotext', '-layout', '-enc', 'UTF-8', str(p), '-'], capture_output=True, text=True).stdout
    out = re.sub(r'[\ue000-\uf8ff]', '', unicodedata.normalize('NFC', out))   # 글머리 기호로 쓰인 사용자 정의 문자(U+F000 등) 제거
    return [l.strip() for l in out.splitlines() if l.strip()]

def parse(p):
    lines = text(p)
    full = ' '.join(lines)
    m = DATE.search(next((l for l in lines if '회의일시' in l), ''))
    date = f'{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}' if m else ''
    dept_line = next((l for l in lines if '소관부서' in l), '')
    depts = [d.strip() for d in dept_line.split(':', 1)[-1].split(',') if d.strip()]
    # '2. 논의 결과' 이후에서 안건별 블록(제목 + 주요내용)을 읽는다
    start = next((i for i, l in enumerate(lines) if '논의 결과' in l), 0)
    items, cur, mode = [], None, None
    for l in lines[start + 1:]:
        a = AGENDA.match(l)
        if a:
            cur = {'kind': a.group(1), 'no': int(a.group(2)), 'title': a.group(3), 'summary': ''}
            items.append(cur); mode = 'title'; continue
        if cur is None:
            continue
        if l.startswith('①'):
            mode = 'summary'; continue
        if l.startswith('②') or l.startswith('③'):
            mode = None; continue
        if mode == 'title':
            cur['title'] += ' ' + l
        elif mode == 'summary':
            cur['summary'] += l.lstrip('- ').strip() + ' '
    for it in items:
        it['title'] = re.sub(r'\s+', ' ', it['title']).strip()
        it['summary'] = it['summary'].strip()
        d = DEPTS.search(it['summary'])
        it['dept'] = d.group(1).strip() if d else (depts[0] if len(depts) == 1 else '')
        blob = it['title'] + ' ' + it['summary']
        it['is_reg_revision'] = '개정' in it['title'] and bool(re.search(r'규정|세칙|기준|강령|규칙|지침|내규', it['title']))
        names = []
        if it['is_reg_revision']:
            for n in REG_NAME.findall(blob):
                # '인사실은 보수규정', '내부통제기준 및 윤리행동강령' 같은 찌꺼기 정리
                n = re.sub(r'^.*?(?:은|는)\s+', '', n)
                n = re.sub(r'^(준법지원실|인사제도|관련|제반)\s*', '', n).strip()
                parts = re.split(r'\s(?:및|와|과)\s', n)
                # 'A기준 및 B강령'은 둘로 나누고, '해외지사 및 사무소 운영규정'처럼 앞쪽이 규정명이 아니면 통째로 둔다
                parts = parts if all(re.search(r'(규정|세칙|기준|강령|규칙|지침)$', x) for x in parts) else [n]
                for x in parts:
                    if x and x != '내규' and x not in names:
                        names.append(x)
        if not it['dept']:
            d = re.search(r'([가-힣]{2,8}실)\s*내규', it['title'])   # '준법지원실 내규(...) 개정' 같은 제목
            it['dept'] = d.group(1) if d else ''
        it['regulations'] = names
    return {'file': p.name, 'date': date, 'depts': depts, 'items': items}

def versions(data_dir, folder):
    sys.path.insert(0, str(Path(__file__).parent))
    from revision_diff import version_date
    return sorted(filter(None, (version_date(f.name) for f in (data_dir / folder).glob('*.pdf'))))

def main(minutes_dir, data_dir, out_dir):
    minutes_dir, data_dir, out_dir = Path(minutes_dir), Path(data_dir), Path(out_dir)
    meetings = sorted((parse(p) for p in minutes_dir.glob('*.pdf')), key=lambda x: x['date'])
    with open(out_dir / 'board_agenda.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.writer(f)
        w.writerow(['date', 'file', 'kind', 'no', 'title', 'dept', 'is_reg_revision', 'regulations', 'summary'])
        for m in meetings:
            for it in m['items']:
                w.writerow([m['date'], m['file'], it['kind'], it['no'], it['title'], it['dept'],
                            it['is_reg_revision'], ';'.join(it['regulations']), it['summary']])
    rep = ['# 이사회 규정 개정 안건 ↔ 내규 버전 대조', '',
           f'회의록 {len(meetings)}개 ({meetings[0]["date"]} ~ {meetings[-1]["date"]}), 안건 {sum(len(m["items"]) for m in meetings)}건.', '',
           '| 의결일 | 안건 | 소관 | 개정 대상 규정 | 받아 둔 버전과 대조 | 주요내용(회의록 원문) |', '| --- | --- | --- | --- | --- | --- |']
    n_rev = 0
    for m in meetings:
        for it in m['items']:
            if not it['is_reg_revision']:
                continue
            n_rev += 1
            checks = []
            for n in it['regulations']:
                folder = REG_FOLDERS.get(re.sub(r'\s+', '', n))
                if not folder:
                    checks.append(f'{n}: 미수집'); continue
                vs = versions(data_dir, folder)
                hit = [v for v in vs if v == m['date'][:7]]
                checks.append(f'{n}: ' + (f'{hit[0]}판 있음 (일치)' if hit else f'같은 달 버전 없음 (보유 {len(vs)}개)'))
            rep.append(f'| {m["date"]} | {it["kind"]} 제{it["no"]}호 {it["title"]} | {it["dept"]} | {", ".join(it["regulations"]) or "?"} | '
                       f'{"<br>".join(checks)} | {it["summary"][:60]} |')
    rep[2] += f' 그중 규정 개정 안건 {n_rev}건.'
    (out_dir / 'board_regulation_match.md').write_text('\n'.join(rep), encoding='utf-8')
    print(f'회의 {len(meetings)}개, 규정 개정 안건 {n_rev}건 -> {out_dir}')

if __name__ == '__main__':
    main(*sys.argv[1:4])
