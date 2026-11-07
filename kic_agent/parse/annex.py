"""별표를 표 셀 단위로 읽는다 (B7, 계획서 §4.2 추가 항목).

목적: 별표의 '어느 항목이 얼마로 바뀌었나'를 보려면 줄이 아니라 셀이 필요하다.
     G7(임원보수규정 별표1 사장 기본연봉 ← 공무원보수규정 별표 32 차관 연봉)이 이 단위로 돈다.
사용: `from kic_agent.parse import annex`
      `annex.law_amounts(law_annex.text)` / `annex.reg_amounts(parsed['annex_lines'])`
입력: 법제처 `별표단위.별표내용`(박스 문자로 그린 표) / 내규 PDF 별표 줄
출력: {항목 이름(공백 제거): 금액(정수)}

#002에서 줄 단위 비교가 흔들린 이유가 여기 있었다 — 한 버전은 '사장 211,462'가 한 줄,
다음 버전은 '사 장'과 '217,382'가 따로였다. 셀 단위로 읽으면 띄어쓰기·줄 나눔이 영향을 주지 않는다.
(#010에서 글자 좌표 리더로 바꾼 뒤 KIC 쪽은 한 줄로 붙어 나오지만, 라벨과 금액이 공백 없이
이어 붙는다: `'사 장230,936'`. 그래서 여기서 다시 나눈다.)
"""
from __future__ import annotations

import json
import re

# 법제처 별표는 박스 문자로 표를 그린다. 세로줄이 칸 경계다.
CELL_SEP = re.compile(r'[│┃|]')
BOX_ONLY = re.compile(r'^[\s─━┌┐└┘├┤┬┴┼┏┓┗┛┣┫┳┻╋┠┨┰┸╂╃╄╅╆┄┈]*$')
AMOUNT = re.compile(r'^([\d,]{3,12})$')
# KIC 별표: 라벨과 금액이 공백 없이 붙는다 ('사 장230,936')
LABEL_AMOUNT = re.compile(r'^(.*?)([\d][\d,]{2,11})\s*$')


def nospace(s: str) -> str:
    return re.sub(r'\s+', '', s or '')


def _to_int(text: str) -> int | None:
    try:
        return int(text.replace(',', ''))
    except ValueError:
        return None


def table_rows(annex_text: str) -> list[list[str]]:
    """별표 내용 -> 셀 행 목록. 박스 선만 있는 줄은 버린다.

    법제처가 `별표내용`을 중첩 리스트(JSON 문자열)로 주기도 하고 그냥 문자열로 주기도 한다.
    """
    if not annex_text:
        return []
    text = annex_text
    if text.lstrip().startswith('['):
        try:
            text = '\n'.join(_flatten_strings(json.loads(text)))
        except Exception:
            pass
    rows = []
    for line in text.splitlines():
        if BOX_ONLY.match(line):
            continue
        if not CELL_SEP.search(line):
            rows.append([line.strip()])
            continue
        cells = [c.strip() for c in CELL_SEP.split(line)]
        rows.append([c for c in cells if c != '' or True])
    return rows


def _flatten_strings(value) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, list):
        out = []
        for v in value:
            out += _flatten_strings(v)
        return out
    return []


def law_amounts(annex_text: str) -> dict[str, int]:
    """법제처 별표(박스 표) -> {항목 이름: 금액}.

    칸이 `… │항목│금액│항목│금액│ …` 꼴로 늘어선다. 항목 이름이 여러 줄에 걸치면
    (`차관 및` / `차관급에 준하는 공무원`) 금액이 있는 첫 줄의 이름만 쓰되,
    이어지는 줄의 이름도 같은 금액에 붙여 둔다 — 어느 쪽으로 찾아도 걸리게.
    """
    out: dict[str, int] = {}
    pending: list[str] = []       # 금액 없이 이름만 있는 칸 (앞 줄의 이어짐)
    for row in table_rows(annex_text):
        cells = [c for c in row if c != '']
        if not cells:
            continue
        # (이름, 금액) 짝으로 훑는다
        i = 0
        row_pairs = []
        while i < len(cells) - 1:
            label, value = cells[i], cells[i + 1]
            amount = _to_int(value) if AMOUNT.match(value) else None
            if amount is not None:
                row_pairs.append((label, amount))
                i += 2
            else:
                i += 1
        if row_pairs:
            for label, amount in row_pairs:
                out[nospace(label)] = amount
                # 앞 줄에 금액 없이 걸려 있던 이름들을 이 금액에 붙인다
                for extra in pending:
                    out.setdefault(nospace(label) + nospace(extra), amount)
            pending = []
        else:
            # 금액이 없는 줄: 이름 이어짐으로 기억해 둔다
            pending = [c for c in cells if not AMOUNT.match(c)]
            # 바로 앞에서 넣은 항목에 이어 붙이기
            if out and pending:
                last_label = list(out)[-1]
                for extra in pending:
                    out.setdefault(last_label + nospace(extra), out[last_label])
    return out


def reg_amounts(annex_lines: list[str], start: str | None = None) -> dict[str, int]:
    """내규 별표 줄 -> {항목 이름: 금액}.

    `start` 를 주면 그 별표 머리(`별표1`)부터 다음 별표 머리 전까지만 본다.
    임원보수규정은 별표1(기본연봉)과 별표2(성과급 지급률)가 이어져 있다.
    """
    lines = annex_lines
    if start:
        key = nospace(start)
        begin = next((i for i, l in enumerate(lines) if key in nospace(l)), None)
        if begin is None:
            return {}
        rest = lines[begin + 1:]
        end = next((i for i, l in enumerate(rest)
                    if re.match(r'^[\[\(（]?별\s*표', l.strip())), len(rest))
        lines = rest[:end]
    out: dict[str, int] = {}
    for line in lines:
        m = LABEL_AMOUNT.match(line.strip())
        if not m:
            continue
        label, amount = nospace(m.group(1)), _to_int(m.group(2))
        if not label or amount is None or amount < 1000:
            continue            # '단위 : 천원', '100%' 같은 줄 거르기
        out.setdefault(label, amount)
    return out


def find_amount(amounts: dict[str, int], *labels: str) -> int | None:
    """항목 이름으로 금액 찾기. 정확히 같은 이름 -> 포함하는 이름 순으로 본다."""
    for label in labels:
        key = nospace(label)
        if key in amounts:
            return amounts[key]
    for label in labels:
        key = nospace(label)
        for name, value in amounts.items():
            if key in name:
                return value
    return None
