"""KIC 내규 PDF -> 조문 구조.

목적: ALIO에서 받은 규정 버전별 PDF를 조문(본문)·부칙·별표로 나눠, 버전 비교와 연결 추출의 입력을 만든다.
     `scripts/revision_diff.py` v2.4의 `pdf_lines`/`parse`를 이관한 것이다(계획서 §4.2).
사용: `from kic_agent.parse.regulation_pdf import parse, version_date`
입력: data/<규정폴더>/<규정명 (YYYY년 M월 개정)>.pdf
출력: parse() -> dict (articles, order, buchik, annex, annex_lines, buchik_items, rev_no, laws, law_arts)

읽기 순서 백엔드 두 가지 (같은 줄 목록을 내도록 맞췄다):
  - `pymupdf`  : PyMuPDF(fitz)의 줄 bbox. **Windows 기본값.**
  - `poppler`  : `pdftotext -bbox-layout`. #001~#004를 돌린 리눅스 작업 공간의 방식.
  Git for Windows에 딸린 `pdftotext`는 poppler가 아니라 Xpdf 4.00이고 `-bbox-layout`이 없다(#010).
  그래서 Windows에서는 pymupdf를 쓰고, 두 백엔드가 같은 결과를 내는지는 회귀 테스트로 지킨다.

PDF 함정 (CLAUDE.md, #001):
  - A4 가로 한 장에 두 쪽을 찍은(2-up) PDF가 있다 -> 가로 쪽은 왼쪽 단 -> 오른쪽 단 순서로 읽는다.
  - 머리말 개정 이력 조각('개 정(3) 2014. 1. 13')과 쪽번호가 본문에 끼어든다 -> 노이즈 줄 제거.
  - 부칙도 `제1조(시행일)`부터 다시 시작한다 -> 부칙 구간을 따로 자른다.
  - 별표 표기가 `[별표1]`과 `(별표1)` 두 가지다.
  - 조문 안의 줄바꿈이 낱말 중간에서 일어난다 -> 조문 텍스트는 공백 없이 잇는다.
"""
from __future__ import annotations

import html
import re
import subprocess
import unicodedata
from pathlib import Path

# ---------- 1. 파일명에서 버전 날짜 읽기 ----------
# '20년 3월'처럼 두 자리 연도도 지원 (2000년대로 해석) — revision_diff v2.1
DATE_PATS = [re.compile(r'(?<!\d)(\d{4}|\d{2})\s*년(?:도)?\s*(\d{1,2})\s*월'),
             re.compile(r'_(\d{4})(\d{2})(\d{2})')]


def version_date(name: str) -> str | None:
    """파일명 -> 'YYYY-MM'. 날짜를 못 읽으면 None."""
    for p in DATE_PATS:
        m = p.search(name)
        if m:
            y = int(m.group(1))
            y = y + 2000 if y < 100 else y
            return f'{y:04d}-{int(m.group(2)):02d}'
    return None


# ---------- 2. PDF -> 줄 목록 (좌표 기반 읽기 순서) ----------
PAGE_RE = re.compile(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', re.S)
LINE_RE = re.compile(r'<line xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="([\d.]+)">(.*?)</line>', re.S)
WORD_RE = re.compile(r'<word[^>]*>([^<]*)</word>')


def _order(items):
    """(열, y묶음, x, 글) 목록 -> 읽는 순서의 글 목록. 두 백엔드가 공유한다."""
    return [t for *_, t in sorted(items)]


def _clean(text: str) -> str:
    return unicodedata.normalize('NFC', html.unescape(text)).strip()


def _lines_poppler(path: Path) -> list[str]:
    doc = subprocess.run(['pdftotext', '-bbox-layout', '-enc', 'UTF-8', str(path), '-'],
                         capture_output=True, text=True, check=True).stdout
    out: list[str] = []
    for pm in PAGE_RE.finditer(doc):
        w, h, body = float(pm.group(1)), float(pm.group(2)), pm.group(3)
        two_up = w > h                      # 가로 쪽 = 두 쪽을 나란히 찍은 장
        items = []
        for lm in LINE_RE.finditer(body):
            x0, y0, x1 = float(lm.group(1)), float(lm.group(2)), float(lm.group(3))
            text = _clean(' '.join(WORD_RE.findall(lm.group(5))))
            col = (0 if (x0 + x1) / 2 < w / 2 else 1) if two_up else 0
            items.append((col, round(y0 / 2), x0, text))   # y를 2pt 단위로 묶어 같은 줄 판정
        out += _order(items)
    return out


def _lines_pymupdf(path: Path) -> list[str]:
    """PyMuPDF 글자 좌표로 줄을 직접 조립한다.

    PyMuPDF의 낱말·줄 묶음(`get_text('words')`, `get_text('dict')`)을 그대로 쓰면 안 된다.
    조문 머리를 `제`·`조`·`목적`을 한 뭉치로, `1`·`(`·`)`를 따로 그린 PDF가 있어
    (휴가세칙 2025-09판) `'제조목적'`, `'1'`, `'('`로 쪼개지고 조문이 하나도 안 잡혔다(#010).
    글자 하나하나의 bbox는 정확하다 — 제(70.9) 1(82.9) 조(88.9) ((100.9) 목적(104.6) )(128.6).
    그래서 글자를 받아 세로 띠로 같은 줄에 묶고 **x 순으로** 이어 붙인다.
    `pdftotext -bbox-layout`이 쪽 전체에서 줄을 다시 조립하는 것과 같은 결과가 된다.
    """
    import pymupdf

    out: list[dict] = []
    with pymupdf.open(path) as doc:
        for page in doc:
            pw, ph = page.rect.width, page.rect.height
            two_up = pw > ph                    # 가로 쪽 = 두 쪽을 나란히 찍은 장
            chars = []
            for block in page.get_text('rawdict')['blocks']:
                if block.get('type') != 0:      # 0 = 글자 블록 (그림은 건너뜀)
                    continue
                for line in block['lines']:
                    for span in line['spans']:
                        for ch in span['chars']:
                            x0, y0, x1, y1 = ch['bbox']
                            if x1 == x0:        # 폭 0인 글자는 기준점 x를 쓴다
                                x0 = ch['origin'][0]
                            col = (0 if x0 < pw / 2 else 1) if two_up else 0
                            chars.append((col, x0, y0, y1, ch['c']))
            chars.sort(key=lambda c: (c[0], c[2], c[1]))        # 열 -> 위아래 -> 좌우
            cur = None                          # 쪽이 바뀌면 줄을 새로 시작한다
            for col, x0, y0, y1, c in chars:
                mid = (y0 + y1) / 2
                # 같은 줄 판정: 글자의 세로 중심이 지금 줄의 띠 안에 들어오면 같은 줄.
                # 글자 크기가 섞여 있어도(제목·본문) 흔들리지 않는다.
                if cur is None or cur['col'] != col or not (cur['y0'] - 1 <= mid <= cur['y1'] + 1):
                    cur = {'col': col, 'y0': y0, 'y1': y1, 'chars': []}
                    out.append(cur)
                cur['chars'].append((x0, c))
                cur['y0'] = min(cur['y0'], y0)
                cur['y1'] = max(cur['y1'], y1)
    # 글자를 x 순으로 붙이고, 이어진 공백은 하나로 줄인다(poppler가 낱말을 ' '로 이은 것과 같아진다).
    lines = [_clean(re.sub(r'\s+', ' ', ''.join(c for _, c in sorted(cur['chars']))))
             for cur in out]
    return [l for l in lines if l]


BACKENDS = {'pymupdf': _lines_pymupdf, 'poppler': _lines_poppler}


def pdf_lines(path, backend: str = 'pymupdf') -> list[str]:
    """PDF -> 읽는 순서의 줄 목록. backend ∈ {'pymupdf', 'poppler'}."""
    if backend not in BACKENDS:
        raise ValueError(f'모르는 backend: {backend} (쓸 수 있는 것: {", ".join(BACKENDS)})')
    return BACKENDS[backend](Path(path))


# ---------- 3. 줄 목록 -> 조문 / 부칙 / 별표·별지 ----------
# 개정 이력 머리말 조각과 쪽번호: '제' '정' '개 정(3) 2014. 1. 13' '2022.' '5. 11' '- 3 -' 등
NOISE = [re.compile(r'^[\d.\s\-–]*$'),
         re.compile(r'^(제|개|정)$'),
         re.compile(r'^(제|개)?\s*정\s*(\(\s*\d+\s*\))?[\d.\s]*$')]
ART = re.compile(r'^제\s*(\d+)\s*조(?:\s*의\s*(\d+))?\s*\(([^)]{1,40})\)')
HEAD = re.compile(r'^제\s*\d+\s*조(?:\s*의\s*\d+)?')
CHAPTER = re.compile(r'^제\s*\d+\s*(장|절|관)(\s|$)')
BUCHIK = re.compile(r'^부\s*칙')
ANNEX = re.compile(r'^[\[［<〈(（]?\s*(별\s*지|별\s*표|서\s*식)')   # '(별표1)' 표기 지원 (v2.2)
BUCHIK_SPLIT = re.compile(r'(?=부\s*칙\s*[(（])')
REV_NO = re.compile(r'개\s*정\s*\(\s*(\d+)\s*\)')
# 머리말 개정 이력: '개 정(26) 2024. 12. 18.' -> (차수, 연, 월, 일). 일이 빠진 판도 있다.
# 이 날짜가 **그 버전의 정확한 개정일**이다(계획서 §3 `reg_versions.revised_on`).
# 파일명은 'YYYY년 M월 개정'이라 월까지만 알 수 있어, 날짜 비교에는 이 값이 필요하다.
# `scripts/compare_laws.py` 의 `kic_exact_dates` 에서 옮겨 왔다(#004).
REV_DATE = re.compile(
    r'개\s*정\s*\(\s*(\d+)\s*\)\s*(\d{4})\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})?')
# 제정판은 '개정(N)' 이 없고 '제 정 2022.5. 11' 뿐이다. 이것을 못 읽으면 그 버전의 날짜가
# 비어 **파이프라인이 그날을 아예 돌지 않는다** — G4b(이해충돌 세칙 2022-05 제정판)가 12년
# 재생에서 통째로 빠져 있었다(#032). 테스트는 `analyze` 를 직접 불러 통과하고 있었다.
ENACT_DATE = re.compile(r'제\s*정\s*(\d{4})\s*\.\s*(\d{1,2})\s*\.\s*(\d{1,2})?')
LAW_REF = re.compile(r'「([^」]{2,60})」')
LAW_ART = re.compile(r'([가-힣]{2,20}법(?:\s*시행령|\s*시행규칙)?)\s*제\s*(\d+)\s*조')


def is_noise(line: str) -> bool:
    return (not line) or any(p.match(line) for p in NOISE)


def nospace(s: str) -> str:
    return re.sub(r'\s+', '', s)


# 항 번호 동그라미 ①~⑮ (U+2460~U+246E). 조문 본문을 항 단위로 자를 때 쓴다.
HANG_MARKS = {chr(0x2460 + i): i + 1 for i in range(15)}
HANG_SPLIT = re.compile(r'(?=[' + ''.join(HANG_MARKS) + r'])')


def split_hang(text: str) -> list[tuple[int, str]]:
    """조문 본문 -> [(항 번호, 항 본문)]. 항이 없으면 [(0, 전체)].

    ① 앞에 오는 머리 부분(조문 제목과 본문 앞머리)은 항 0으로 둔다.
    항 번호가 1부터 순서대로 올라가지 않으면(본문에 동그라미 숫자가 다른 뜻으로 쓰인 경우)
    자르지 않고 통째로 돌려준다.
    """
    parts = [p for p in HANG_SPLIT.split(text) if p]
    if len(parts) < 2:
        return [(0, text)]
    out, expected = [], 1
    for i, part in enumerate(parts):
        mark = part[0]
        if mark not in HANG_MARKS:
            if i == 0:
                out.append((0, part))
                continue
            return [(0, text)]
        if HANG_MARKS[mark] != expected:
            return [(0, text)]
        out.append((expected, part))
        expected += 1
    return out


def parse(path, backend: str = 'pymupdf') -> dict:
    """규정 PDF 한 개 -> 조문 구조. revision_diff v2.4 `parse`와 같은 결과를 낸다."""
    lines = pdf_lines(path, backend)
    full = ' '.join(lines)
    revs = [int(x) for x in REV_NO.findall(full)]
    arts: dict[str, dict] = {}
    order: list[str] = []
    buchik: list[str] = []
    annex: list[str] = []
    state, cur, last_num = 'head', None, (0, 0)
    for line in lines:
        if is_noise(line):
            continue
        if state in ('head', 'body'):
            m = ART.match(line)
            # 본문 속 다른 조문 인용이 줄 앞에 걸리는 경우 방지: 조 번호는 늘어나기만 한다
            if m and (int(m.group(1)), int(m.group(2) or 0)) > last_num:
                num = (int(m.group(1)), int(m.group(2) or 0))
                key = f'제{num[0]}조' + (f'의{num[1]}' if num[1] else '')
                cur = {'title': m.group(3).strip(), 'text': [line]}
                arts[key] = cur
                order.append(key)
                last_num, state = num, 'body'
                continue
            if state == 'body':
                if BUCHIK.match(line):
                    state = 'buchik'
                    buchik.append(line)
                    continue
                if ANNEX.match(line):
                    state = 'annex'
                    annex.append(line)
                    continue
                if CHAPTER.match(line):
                    continue
                cur['text'].append(line)
        elif state == 'buchik':
            if ANNEX.match(line):
                state = 'annex'
                annex.append(line)
            else:
                buchik.append(line)
        else:
            annex.append(line)
    for a in arts.values():
        a['text'] = ''.join(a['text'])      # 줄바꿈이 낱말 중간에서 일어나므로 붙인다
    body_full = ' '.join(a['text'] for a in arts.values())
    laws = sorted({nospace(x) for x in LAW_REF.findall(full)})
    law_arts = sorted({nospace(m.group(1)) + ' 제' + m.group(2) + '조' for m in LAW_ART.finditer(body_full)})
    buchik_items = [x for x in BUCHIK_SPLIT.split(''.join(buchik)) if x.strip()]
    return {'articles': arts, 'order': order, 'buchik': ''.join(buchik), 'annex': ''.join(annex),
            'annex_lines': [nospace(l) for l in annex if nospace(l)], 'buchik_items': buchik_items,
            'rev_no': max(revs) if revs else 0, 'laws': laws, 'law_arts': law_arts,
            'revised_on': revised_on(full)}


def revised_on(full_text: str) -> str:
    """머리말 개정 이력의 **마지막 개정일** -> 'YYYY-MM-DD'. 못 찾으면 ''.

    차수가 가장 큰 항목의 날짜를 쓴다 — 머리말에 제정부터 순서대로 적혀 있지만 줄 나눔이
    흔들려 '마지막 줄'로는 못 가린다(#001의 머리말 노이즈). 일(日)이 빠진 판은 1일로 둔다.

    **왜 필요한가**: 파일명은 `(2024년도 12월 개정)`처럼 **월까지만** 알려 준다. 갈래 B를
    '내규가 바뀐 날'에 돌리려면(flow 2) 정확한 날짜가 있어야 한다. 계획서 §3이 이 값을
    `reg_versions.revised_on` 으로 두라고 적어 뒀고, 정답표의 `kic_revised_on` 과 맞춰 검증한다.
    """
    found = REV_DATE.findall(full_text or '')
    if found:
        n, y, m, d = max(found, key=lambda x: int(x[0]))
        return f'{y}-{int(m):02d}-{int(d or 1):02d}'
    enact = ENACT_DATE.search(full_text or '')      # 제정판 (개정 이력이 없다)
    if enact:
        y, m, d = enact.groups()
        return f'{y}-{int(m):02d}-{int(d or 1):02d}'
    return ''
