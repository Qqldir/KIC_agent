#!/usr/bin/env python3
"""
KIC 내부규정 버전별 PDF -> 조문 단위 개정 규모 분석  (v2.4)

목적: 규정마다 이웃한 두 버전을 비교해 '얼마나 많이, 어디가' 바뀌었는지 수치로 만든다.
      백테스트 정답 쌍(어느 개정에서 어느 조문이 바뀌었나)의 원천 데이터가 된다.

사용: python3 scripts/revision_diff.py data analysis
입력: data/<규정폴더>/<규정명 (YYYY년 M월 개정)>.pdf  (파일명에 날짜가 있어야 함)
출력: analysis/revision_summary.csv   이웃 버전 쌍별 지표 한 줄씩
      analysis/revision_report.md     사람용 보고서 (규정별 표 + 바뀐 조문 목록)
      analysis/revision_detail.json   바뀐 조문의 구/신 원문 (백테스트 정답 재료)

v1 -> v2 변경
  - 읽기 순서: A4 가로 한 장에 두 쪽을 찍은(2-up) PDF가 있어 기본 추출이 좌우 단을 섞었다.
    pdftotext -bbox-layout 좌표로 줄을 받고, 가로 쪽은 왼쪽 단 -> 오른쪽 단 순서로 읽는다.
  - 조문 짝 맞추기: 조문 하나가 들어가거나 빠지면 뒤 번호가 다 밀린다. 번호 대신 제목 순서열로 정렬하고,
    안 맞는 구간은 내용 유사도로 짝짓는다. 번호만 바뀐 조문은 변경으로 세지 않는다.
  - 자구 수정(문자 2% 미만)을 실질 변경과 분리.
  - 상위 법령 조문 인용("공사법 제26조")도 수집.
"""
import re, sys, csv, json, html, subprocess, difflib, unicodedata
from pathlib import Path

# ---------- 1. 파일명에서 버전 날짜 읽기 ----------
# v2.1: '20년 3월'처럼 두 자리 연도도 지원 (2000년대로 해석)
DATE_PATS = [re.compile(r'(?<!\d)(\d{4}|\d{2})\s*년(?:도)?\s*(\d{1,2})\s*월'),
             re.compile(r'_(\d{4})(\d{2})(\d{2})')]

def version_date(name):
    for p in DATE_PATS:
        m = p.search(name)
        if m:
            y = int(m.group(1))
            y = y + 2000 if y < 100 else y
            return f"{y:04d}-{int(m.group(2)):02d}"
    return None

# ---------- 2. PDF -> 줄 목록 (좌표 기반 읽기 순서) ----------
PAGE_RE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', re.S)
LINE_RE = re.compile(r'<line xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</line>', re.S)
WORD_RE = re.compile(r'<word[^>]*>([^<]*)</word>')

def pdf_lines(path):
    doc = subprocess.run(['pdftotext', '-bbox-layout', '-enc', 'UTF-8', str(path), '-'],
                         capture_output=True, text=True, check=True).stdout
    out = []
    for pm in PAGE_RE.finditer(doc):
        w, h, body = float(pm.group(1)), float(pm.group(2)), pm.group(3)
        two_up = w > h                      # 가로 쪽 = 두 쪽을 나란히 찍은 장
        items = []
        for lm in LINE_RE.finditer(body):
            x0, y0, x1 = float(lm.group(1)), float(lm.group(2)), float(lm.group(3))
            text = html.unescape(' '.join(WORD_RE.findall(lm.group(5))))
            text = unicodedata.normalize('NFC', text).strip()
            col = (0 if (x0 + x1) / 2 < w / 2 else 1) if two_up else 0
            items.append((col, round(y0 / 2), x0, text))   # y를 2pt 단위로 묶어 같은 줄 판정
        out += [t for *_, t in sorted(items)]
    return out

# ---------- 3. 줄 목록 -> 조문 / 부칙 / 별표·별지 ----------
# 개정 이력 머리말 조각과 쪽번호: "제" "정" "개 정(3) 2014. 1. 13" "2022." "5. 11" "- 3 -" 등
NOISE = [re.compile(r'^[\d.\s\-–]*$'),
         re.compile(r'^(제|개|정)$'),
         re.compile(r'^(제|개)?\s*정\s*(\(\s*\d+\s*\))?[\d.\s]*$')]
ART = re.compile(r'^제\s*(\d+)\s*조(?:\s*의\s*(\d+))?\s*\(([^)]{1,40})\)')
HEAD = re.compile(r'^제\s*\d+\s*조(?:\s*의\s*\d+)?')
CHAPTER = re.compile(r'^제\s*\d+\s*(장|절|관)(\s|$)')
BUCHIK = re.compile(r'^부\s*칙')
ANNEX = re.compile(r'^[\[［<〈(（]?\s*(별\s*지|별\s*표|서\s*식)')   # v2.2: '(별표1)' 표기 지원
BUCHIK_SPLIT = re.compile(r'(?=부\s*칙\s*[(（])')
REV_NO = re.compile(r'개\s*정\s*\(\s*(\d+)\s*\)')
LAW_REF = re.compile(r'「([^」]{2,60})」')
LAW_ART = re.compile(r'([가-힣]{2,20}법(?:\s*시행령|\s*시행규칙)?)\s*제\s*(\d+)\s*조')

def is_noise(l):
    return (not l) or any(p.match(l) for p in NOISE)

def nospace(s):
    return re.sub(r'\s+', '', s)

def parse(path):
    lines = pdf_lines(path)
    full = ' '.join(lines)
    revs = [int(x) for x in REV_NO.findall(full)]
    arts, order, buchik, annex = {}, [], [], []
    state, cur, last_num = 'head', None, (0, 0)
    for l in lines:
        if is_noise(l):
            continue
        if state in ('head', 'body'):
            m = ART.match(l)
            # 본문 속 다른 조문 인용이 줄 앞에 걸리는 경우 방지: 조 번호는 늘어나기만 한다
            if m and (int(m.group(1)), int(m.group(2) or 0)) > last_num:
                num = (int(m.group(1)), int(m.group(2) or 0))
                key = f"제{num[0]}조" + (f"의{num[1]}" if num[1] else "")
                cur = {'title': m.group(3).strip(), 'text': [l]}
                arts[key] = cur; order.append(key)
                last_num, state = num, 'body'
                continue
            if state == 'body':
                if BUCHIK.match(l):
                    state = 'buchik'; buchik.append(l); continue
                if ANNEX.match(l):
                    state = 'annex'; annex.append(l); continue
                if CHAPTER.match(l):
                    continue
                cur['text'].append(l)
        elif state == 'buchik':
            if ANNEX.match(l):
                state = 'annex'; annex.append(l)
            else:
                buchik.append(l)
        else:
            annex.append(l)
    for a in arts.values():
        a['text'] = ''.join(a['text'])      # 줄바꿈이 낱말 중간에서 일어나므로 붙인다
    body_full = ' '.join(a['text'] for a in arts.values())
    laws = sorted({nospace(x) for x in LAW_REF.findall(full)})
    law_arts = sorted({nospace(m.group(1)) + ' 제' + m.group(2) + '조' for m in LAW_ART.finditer(body_full)})
    buchik_items = [x for x in BUCHIK_SPLIT.split(''.join(buchik)) if x.strip()]
    return {'articles': arts, 'order': order, 'buchik': ''.join(buchik), 'annex': ''.join(annex),
            'annex_lines': [nospace(l) for l in annex if nospace(l)], 'buchik_items': buchik_items,
            'rev_no': max(revs) if revs else 0, 'laws': laws, 'law_arts': law_arts}

# ---------- 4. 두 버전 비교 ----------
def change_ratio(a, b):
    a, b = nospace(a), nospace(b)          # 띄어쓰기 차이는 개정으로 보지 않는다
    if not a and not b:
        return 0.0
    return 1 - difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()

def changed_chars(a, b):
    """v2.3: 두 문자열에서 바뀐 글자 수 (공백 제외). 전체 본문을 통째로 비교하면 느려서 조문 단위로 센다."""
    a, b = nospace(a), nospace(b)
    return sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in
               difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if op != 'equal')

def line_change_ratio(old_lines, new_lines):
    """v2.3: 별표·별지 변경률을 줄 단위로 (바뀐 줄의 글자 수 / 전체 글자 수)."""
    tot = max(sum(map(len, old_lines)), sum(map(len, new_lines)))
    if tot == 0:
        return 0.0
    ch = sum(max(sum(map(len, old_lines[i1:i2])), sum(map(len, new_lines[j1:j2]))) for op, i1, i2, j1, j2 in
             difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False).get_opcodes() if op != 'equal')
    return min(1.0, ch / tot)

def body_wo_no(text):                       # 조 번호만 뗀 본문 (번호만 바뀐 조문을 변경으로 세지 않기 위해)
    return HEAD.sub('', text, count=1)

def align(old, new):
    """조문 짝 맞추기: 1) 제목 순서열 정렬  2) 정렬 안 되는 구간은 내용 유사도 0.4 이상끼리 짝."""
    ok, nk = old['order'], new['order']
    oa, na = old['articles'], new['articles']
    ot = [nospace(oa[k]['title']) for k in ok]
    nt = [nospace(na[k]['title']) for k in nk]
    pairs, added, deleted = [], [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ot, nt, autojunk=False).get_opcodes():
        if op == 'equal':
            pairs += list(zip(range(i1, i2), range(j1, j2)))
        elif op == 'insert':
            added += range(j1, j2)
        elif op == 'delete':
            deleted += range(i1, i2)
        else:
            cand = sorted(((1 - change_ratio(body_wo_no(oa[ok[i]]['text']), body_wo_no(na[nk[j]]['text'])), i, j)
                           for i in range(i1, i2) for j in range(j1, j2)), reverse=True)
            ui, uj = set(), set()
            for sim, i, j in cand:
                if sim < 0.4:
                    break
                if i in ui or j in uj:
                    continue
                pairs.append((i, j)); ui.add(i); uj.add(j)
            deleted += [i for i in range(i1, i2) if i not in ui]
            added += [j for j in range(j1, j2) if j not in uj]
    return ([(ok[i], nk[j]) for i, j in sorted(pairs)],
            [nk[j] for j in sorted(added)], [ok[i] for i in sorted(deleted)])

def compare(old, new):
    oa, na = old['articles'], new['articles']
    pairs, added, deleted = align(old, new)
    modified, renumbered = [], []
    for ko, kn in pairs:
        a_t, b_t = body_wo_no(oa[ko]['text']), body_wo_no(na[kn]['text'])
        if nospace(a_t) != nospace(b_t):
            modified.append((ko, kn, change_ratio(a_t, b_t)))
        elif ko != kn:
            renumbered.append((ko, kn))
    # v2.3: 본문 변경률 = (변경 조문의 바뀐 글자 + 신설·삭제 조문 글자) / 본문 글자 수
    tot = max(sum(len(nospace(body_wo_no(oa[k]['text']))) for k in old['order']),
              sum(len(nospace(body_wo_no(na[k]['text']))) for k in new['order'])) or 1
    ch = sum(changed_chars(body_wo_no(oa[ko]['text']), body_wo_no(na[kn]['text'])) for ko, kn, _ in modified)
    ch += sum(len(nospace(na[k]['text'])) for k in added) + sum(len(nospace(oa[k]['text'])) for k in deleted)
    body_r = min(1.0, ch / tot)
    annex_r = line_change_ratio(old['annex_lines'], new['annex_lines'])
    annex_diff = [(op, old['annex_lines'][i1:i2], new['annex_lines'][j1:j2]) for op, i1, i2, j1, j2 in
                  difflib.SequenceMatcher(None, old['annex_lines'], new['annex_lines'], autojunk=False).get_opcodes()
                  if op != 'equal']
    old_b = {nospace(x) for x in old['buchik_items']}
    new_buchik = [x for x in new['buchik_items'] if nospace(x) not in old_b]
    minor = [m for m in modified if m[2] < 0.02]           # 자구 수정 수준 (문자 2% 미만)
    real = [m for m in modified if m[2] >= 0.02]
    n_real = len(added) + len(deleted) + len(real)
    if n_real == 0 and not minor and annex_r < 0.01:
        level = '형식'
    elif n_real == 0 and not minor:
        level = '별표만'                                   # v2.2: 본문 그대로, 별표·별지만 변경
    elif len(added) + len(deleted) >= 3 or body_r >= 0.10 or (n_real >= 10 and body_r >= 0.03):
        level = '대'
    elif n_real >= 3 or body_r >= 0.02:
        level = '중'
    else:
        level = '소'
    return {'n_old': len(oa), 'n_new': len(na), 'added': added, 'deleted': deleted,
            'real': real, 'minor': minor, 'renumbered': renumbered,
            'body_change_pct': round(body_r * 100, 1), 'annex_change_pct': round(annex_r * 100, 1), 'level': level,
            'annex_diff': annex_diff, 'new_buchik': new_buchik,
            'laws_added': sorted(set(new['laws']) - set(old['laws'])),
            'laws_removed': sorted(set(old['laws']) - set(new['laws'])),
            'law_arts_added': sorted(set(new['law_arts']) - set(old['law_arts'])),
            'law_arts_removed': sorted(set(old['law_arts']) - set(new['law_arts']))}

# ---------- 5. 실행 ----------
def main(data_dir, out_dir):
    data_dir, out_dir = Path(data_dir), Path(out_dir)
    out_dir.mkdir(exist_ok=True)
    rows, detail, overview, body = [], {}, [], []
    # v2.4: 규정이 아닌 자료 폴더(이사회 회의록 등)는 제외
    EXCLUDE = {'Board_minutes'}
    for reg_dir in sorted(p for p in data_dir.iterdir() if p.is_dir() and p.name not in EXCLUDE):
        pdfs = [(version_date(p.name), p) for p in reg_dir.glob('*.pdf')]
        skipped = [p.name for d, p in pdfs if d is None]
        pdfs = sorted((d, p) for d, p in pdfs if d)
        body.append(f'## {reg_dir.name}')
        if len(pdfs) < 2:
            body += [f'버전 {len(pdfs)}개라 비교할 쌍이 없다.', '']
            continue
        parsed = [(d, p, parse(p)) for d, p in pdfs]
        last = parsed[-1][2]
        body += [f'버전 {len(pdfs)}개 ({pdfs[0][0]} ~ {pdfs[-1][0]}), 최신판 조문 {len(last["articles"])}개, 개정 차수 {last["rev_no"]}.',
                 f'- 최신판이 인용하는 법령(「」 표기): {", ".join(last["laws"]) or "없음"}',
                 f'- 최신판 본문의 법령 조문 인용: {", ".join(last["law_arts"][:12]) or "없음"}', '',
                 '| 구 → 신 | 등급 | 조문 수 | 신설 | 삭제 | 실질 변경 | 자구 수정 | 번호만 이동 | 본문 변경% | 별표·별지 변경% |',
                 '| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |']
        detail[reg_dir.name], notes, levels = [], [], []
        for (d0, p0, a), (d1, p1, b) in zip(parsed, parsed[1:]):
            c = compare(a, b)
            levels.append(c['level'])
            rows.append({'regulation': reg_dir.name, 'old': d0, 'new': d1, 'old_rev_no': a['rev_no'],
                         'new_rev_no': b['rev_no'], 'level': c['level'], 'n_old': c['n_old'], 'n_new': c['n_new'],
                         'added': len(c['added']), 'deleted': len(c['deleted']), 'modified_real': len(c['real']),
                         'modified_minor': len(c['minor']), 'renumbered_only': len(c['renumbered']),
                         'body_change_pct': c['body_change_pct'], 'annex_change_pct': c['annex_change_pct'],
                         'laws_added': ';'.join(c['laws_added'] + c['law_arts_added']),
                         'laws_removed': ';'.join(c['laws_removed'] + c['law_arts_removed'])})
            body.append(f'| {d0} → {d1} | {c["level"]} | {c["n_old"]}→{c["n_new"]} | {len(c["added"])} | '
                        f'{len(c["deleted"])} | {len(c["real"])} | {len(c["minor"])} | {len(c["renumbered"])} | '
                        f'{c["body_change_pct"]} | {c["annex_change_pct"]} |')
            note = [f'- **{d0} → {d1}** ({c["level"]})']
            if c['added']:
                note.append('  - 신설: ' + ', '.join(f'{k}({b["articles"][k]["title"]})' for k in c['added']))
            if c['deleted']:
                note.append('  - 삭제: ' + ', '.join(f'{k}({a["articles"][k]["title"]})' for k in c['deleted']))
            top = sorted(c['real'], key=lambda x: -x[2])
            if top:
                note.append('  - 실질 변경(큰 순): ' + ', '.join(f'{kn}({b["articles"][kn]["title"]}) {r*100:.0f}%'
                                                          for ko, kn, r in top[:10])
                            + (f' 외 {len(top) - 10}개' if len(top) > 10 else ''))
            if c['minor']:
                note.append('  - 자구 수정: ' + ', '.join(kn for ko, kn, r in c['minor']))
            la, lr = c['laws_added'] + c['law_arts_added'], c['laws_removed'] + c['law_arts_removed']
            if la or lr:
                note.append(f'  - 인용 법령 변화: 추가 {la} / 삭제 {lr}')
            if not (c['added'] or c['deleted'] or c['real'] or c['minor']):
                note.append('  - 본문 조문 변화 없음')
            if c['annex_diff'] and c['annex_change_pct'] < 60:
                shown = c['annex_diff'][:4]
                note.append('  - 별표 바뀐 줄: ' + ' / '.join(f"「{' '.join(o)[:40]}」→「{' '.join(n)[:40]}」" for op, o, n in shown)
                            + (f' 외 {len(c["annex_diff"]) - 4}곳' if len(c['annex_diff']) > 4 else ''))
            elif c['annex_diff']:
                note.append(f'  - 별표·별지 대폭 변경 또는 신설 ({c["annex_change_pct"]}%)')
            if c['new_buchik']:
                note.append('  - 새 부칙: ' + ' | '.join(x[:90] for x in c['new_buchik']))
            notes += note
            detail[reg_dir.name].append({
                'old': d0, 'new': d1, 'old_file': p0.name, 'new_file': p1.name, 'level': c['level'],
                'body_change_pct': c['body_change_pct'], 'annex_change_pct': c['annex_change_pct'],
                'annex_diff': [{'op': op, 'old': o, 'new': n} for op, o, n in c['annex_diff']],
                'new_buchik': c['new_buchik'],
                'added': [{'key': k, 'title': b['articles'][k]['title'], 'new': b['articles'][k]['text']} for k in c['added']],
                'deleted': [{'key': k, 'title': a['articles'][k]['title'], 'old': a['articles'][k]['text']} for k in c['deleted']],
                'modified': [{'old_key': ko, 'new_key': kn, 'title': b['articles'][kn]['title'],
                              'change_pct': round(r * 100, 1), 'minor': r < 0.02,
                              'old': a['articles'][ko]['text'], 'new': b['articles'][kn]['text']}
                             for ko, kn, r in c['real'] + c['minor']]})
        body += [''] + notes + ([''] + [f'날짜를 못 읽어 뺀 파일: {", ".join(skipped)}'] if skipped else []) + ['']
        overview.append((reg_dir.name, len(pdfs), f'{pdfs[0][0]} ~ {pdfs[-1][0]}', len(levels),
                         levels.count('대'), levels.count('중'), levels.count('소'), levels.count('별표만'), levels.count('형식')))
    report = ['# KIC 내부규정 개정 규모 분석', '',
              '이웃한 두 버전을 조문 단위로 비교했다. 조문 짝은 제목 순서로 맞추고, 번호만 밀린 조문과 띄어쓰기 차이는 개정으로 세지 않는다.',
              '- 실질 변경 = 문자 2% 이상 바뀐 조문. 2% 미만은 "자구 수정"으로 따로 센다.',
              '- 등급: 대(신설·삭제 3개 이상, 본문 10% 이상, 또는 실질 변경 10개 이상이면서 본문 3% 이상) / '
              '중(신설+삭제+실질 변경 3개 이상 또는 본문 2% 이상) / 소(그 아래) / 별표만(본문 그대로, 별표·별지만 변경) / 형식(변화 없음)', '',
              '## 규정별 한눈에 보기', '',
              '| 규정 | 버전 수 | 기간 | 비교 쌍 | 대 | 중 | 소 | 별표만 | 형식 |', '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    report += [f'| {r[0]} | {r[1]} | {r[2]} | {r[3]} | {r[4]} | {r[5]} | {r[6]} | {r[7]} | {r[8]} |' for r in overview] + [''] + body
    with open(out_dir / 'revision_summary.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    (out_dir / 'revision_detail.json').write_text(json.dumps(detail, ensure_ascii=False, indent=1), encoding='utf-8')
    (out_dir / 'revision_report.md').write_text('\n'.join(report), encoding='utf-8')
    print(f'{len(rows)}개 버전 쌍 분석 완료 -> {out_dir}')

if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
