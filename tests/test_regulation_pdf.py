"""내규 PDF 파서·버전 비교 회귀 테스트 (계획서 §4.2 완료 기준).

`kic_agent.parse.regulation_pdf` + `kic_agent.detect.reg_diff`가
`scripts/revision_diff.py` v2.4(리눅스 poppler)로 만든 `analysis/revision_detail.json`과
같은 조문 변경 목록을 내는지 확인한다. 읽기 백엔드가 poppler -> pymupdf로 바뀌었기 때문이다(#010).

비교 기준: 띄어쓰기는 무시한다. 비교 로직 전체가 `nospace()` 위에서 돌아가므로
공백 차이는 판정에 영향이 없고, 두 리더의 낱말 이어 붙이기 방식이 원래 다르다.

사용: python -m pytest tests/test_regulation_pdf.py
"""
import re

import pytest

from kic_agent import config
from kic_agent.parse.regulation_pdf import parse, version_date

PCT_TOL = 0.5       # 변경률 허용 오차 (%p)

# poppler가 버린 글자를 pymupdf가 잡아내 본문이 달라지는 조문.
# 셋 다 조문 안에 예시 서식이 끼어 있고, 그 빈 날짜칸('20 . . .')의 '20'과 마침표다.
# pymupdf 쪽이 PDF에 실제로 있는 글자를 더 온전히 읽은 것이라 기준을 바꾸지 않고 예외로 둔다.
FORM_BLANK_EXCEPTIONS = {
    ('security_rule', 0, '제26조'),
    ('security_rule', 1, '제40조'),
    ('security_rule', 3, '제24조'),
    ('security_rule', 3, '제42조'),
}


def nospace(s: str) -> str:
    return re.sub(r'\s+', '', s or '')


def test_version_date():
    assert version_date('휴가세칙(2024년도 12월 개정).pdf') == '2024-12'
    assert version_date('내부통제기준_20160712.pdf') == '2016-07'
    assert version_date('임원보수규정(20년 3월 개정).pdf') == '2020-03'      # 두 자리 연도 (v2.1)
    assert version_date('규정.pdf') is None


def test_folders_and_pairs(baseline, current):
    """규정 폴더와 버전 쌍의 수가 기준과 같다."""
    assert sorted(current) == sorted(baseline)
    for folder in baseline:
        assert len(current[folder]) == len(baseline[folder]), folder


@pytest.mark.parametrize('field', ['level', 'added', 'deleted', 'modified'])
def test_article_changes_match_baseline(baseline, current, field):
    """등급과 신설·삭제·변경 조문 목록이 기준과 같다."""
    wrong = []
    for folder, pairs in baseline.items():
        for i, (exp, got) in enumerate(zip(pairs, current[folder])):
            if field == 'level':
                e, g = exp['level'], got['level']
            elif field == 'modified':
                e = sorted(x['new_key'] for x in exp['modified'])
                g = sorted(x['new_key'] for x in got['modified'])
            else:
                e = [x['key'] for x in exp[field]]
                g = [x['key'] for x in got[field]]
            if e != g:
                wrong.append(f'{folder}[{i}] {exp["old"]}→{exp["new"]}: 기준 {e} / 현재 {g}')
    assert not wrong, '\n'.join(wrong)


def test_changed_article_text_matches_baseline(baseline, current):
    """바뀐 조문의 구/신 원문이 기준과 같다 (띄어쓰기 무시). 백테스트 정답의 원천이라 중요하다."""
    wrong = []
    for folder, pairs in baseline.items():
        for i, (exp, got) in enumerate(zip(pairs, current[folder])):
            g_by_key = {x['new_key']: x for x in got['modified']}
            for e in exp['modified']:
                g = g_by_key.get(e['new_key'])
                if g is None or (folder, i, e['new_key']) in FORM_BLANK_EXCEPTIONS:
                    continue
                for side in ('old', 'new'):
                    if nospace(e[side]) != nospace(g[side]):
                        wrong.append(f'{folder}[{i}] {e["new_key"]} {side} 불일치')
                if abs(e['change_pct'] - g['change_pct']) > PCT_TOL:
                    wrong.append(f'{folder}[{i}] {e["new_key"]} 변경률 '
                                 f'{e["change_pct"]} vs {g["change_pct"]}')
    assert not wrong, '\n'.join(wrong)


def test_body_change_pct_matches_baseline(baseline, current):
    wrong = [f'{folder}[{i}] {exp["body_change_pct"]} vs {got["body_change_pct"]}'
             for folder, pairs in baseline.items()
             for i, (exp, got) in enumerate(zip(pairs, current[folder]))
             if abs(exp['body_change_pct'] - got['body_change_pct']) > PCT_TOL]
    assert not wrong, '\n'.join(wrong)


# ---------- 파서가 실제로 맞게 읽었는지 (원문 대조로 확인한 값) ----------

def test_vacation_18_norm_elements():
    """휴가세칙 제18조(육아시간)의 규범 요소 네 개. G1의 정답 근거이고, #010에서 깨졌던 조문이다.

    2025-09판은 조문 머리를 `제`·`조`·`목적`과 `1`·`(`·`)`로 나눠 그린 PDF라
    PyMuPDF의 낱말 묶음으로 읽으면 조문이 0개로 나왔다. 글자 좌표 조립으로 고쳤다.
    """
    for name in ('휴가세칙(2024년도 12월 개정).pdf', '휴가세칙(2025년도 9월 개정).pdf'):
        r = parse(config.DATA / 'vacation_rule' / name)
        assert len(r['articles']) == 19, name
        text = nospace(r['articles']['제18조']['text'])
        assert r['articles']['제18조']['title'] == '육아시간', name
        for element in ('만8세이하', '초등학교2학년이하', '36개월', '1일최대2시간'):
            assert element in text, f'{name}: {element}'


def test_two_up_pdf_read_order():
    """A4 가로 2-up PDF: 업무분장세칙 2026-02판이 제1조부터 순서대로 읽힌다 (#001 v1 오류 해소 확인)."""
    r = parse(config.DATA / 'work_assign_rule' / '업무분장세칙 (2026년도 2월 개정).pdf')
    assert r['order'][0] == '제1조'
    nums = [int(re.match(r'제(\d+)조', k).group(1)) for k in r['order']]
    assert nums == sorted(nums), nums
    assert len(nums) >= 30


def test_buchik_separated_from_body():
    """부칙의 제1조(시행일)가 본문 제1조와 섞이지 않는다 (#000에서 겪은 함정)."""
    r = parse(config.DATA / 'inner_control_stand' / '내부통제기준 (2026년 9월 개정).pdf')
    assert r['articles']['제1조']['title'] == '목적'
    assert '시행일' in r['buchik']
    assert len(r['buchik_items']) >= 5
