"""명시적 인용 추출 완료 기준 (B3, 계획서 §4.4).

표의 9건은 모두 내규 원문에서 직접 눈으로 확인한 인용이다(#008, #011).
`expected`는 (조문키, 대상 이름, 조, 가지, 항, 호) — None은 '지정 없음'.

사용: python -m pytest tests/test_explicit_links.py
"""
import pytest

from kic_agent import config
from kic_agent.link.explicit import (alias_table, canonical_law, extract_regulation,
                                     nospace, vocabulary)
from kic_agent.parse.regulation_pdf import parse, split_hang

# (reg_id, PDF 파일명) -> 그 버전에서 반드시 나와야 하는 연결
GOLD = {
    ('inner_control_stand', '내부통제기준 (2026년 9월 개정).pdf'): [
        ('제1조', '한국투자공사법', 26, 0, None, None),
        ('제1조', '한국투자공사법 시행령', 10, 0, None, None),
        ('제20조', '자본시장과 금융투자업에 관한 법률 시행령', 64, 0, 2, None),
    ],
    ('conflict_prevention_rule', '이해충돌 방지제도 운영세칙 (2025년 1월 1차 개정).pdf'): [
        ('제1조', '공직자의 이해충돌 방지법', None, 0, None, None),
        ('제1조', '공직자의 이해충돌 방지법 시행령', None, 0, None, None),
        ('제2조', '공직자의 이해충돌 방지법', 25, 0, None, None),
        ('제2조', '공직자의 이해충돌 방지법 시행령', 31, 0, None, None),
        ('제3조', '공직자의 이해충돌 방지법', 2, 0, None, 6),
        ('제14조', '공직자의 이해충돌 방지법', 21, 0, None, None),
        ('제15조', '공직자의 이해충돌 방지법', 22, 0, 1, None),
    ],
    ('work_assign_rule', '업무분장세칙 (2026년도 8월 개정).pdf'): [
        ('제1조', '직제규정', 3, 0, 4, None),
    ],
    ('exec_pay_rule', '임원보수규정(26년 3월 개정).pdf'): [
        ('제3조', '보수규정', None, 0, None, None),
    ],
}


@pytest.fixture(scope='session')
def extracted() -> dict:
    return {key: extract_regulation(config.DATA / key[0] / key[1], key[0]) for key in GOLD}


def _found(cits) -> set:
    return {(c.article_key, c.law_name, c.jo, c.jo_branch, c.hang_law, c.ho_law) for c in cits}


@pytest.mark.parametrize('key', list(GOLD), ids=lambda k: k[0])
def test_gold_citations_found(extracted, key):
    missing = [e for e in GOLD[key] if e not in _found(extracted[key])]
    assert not missing, f'{key[0]} 에서 못 찾은 연결: {missing}'


def test_gold_citations_auto_confirmed(extracted):
    """표의 9건은 글에 명시된 인용이라 사람 확인 없이 자동 확정이어야 한다."""
    weak = []
    for key, expected in GOLD.items():
        by_tuple = {(c.article_key, c.law_name, c.jo, c.jo_branch, c.hang_law, c.ho_law): c
                    for c in extracted[key]}
        for e in expected:
            c = by_tuple.get(e)
            if c and c.status != 'auto_confirmed':
                weak.append(f'{key[0]} {e} -> {c.status}')
    assert not weak, '\n'.join(weak)


def test_evidence_is_verbatim(extracted):
    """근거 문장은 원문에 그대로 있어야 한다 (verify.py 의 원문 대조 전제, 계획서 §4.11)."""
    bad = []
    for key, cits in extracted.items():
        parsed = parse(config.DATA / key[0] / key[1])
        for c in cits:
            source = nospace(parsed['articles'][c.article_key]['text'])
            if nospace(c.evidence_reg) not in source:
                bad.append(f'{key[0]} {c.article_key} {c.law_name}: {c.evidence_reg[:60]}')
    assert not bad, '\n'.join(bad)


def test_relation_type_junyong_is_benchmark(extracted):
    """'준용'은 벤치마크 관계다 — 임원보수규정 제3조 → 「보수규정」 (계획서 §4.4 표 마지막 줄)."""
    cits = extracted[('exec_pay_rule', '임원보수규정(26년 3월 개정).pdf')]
    c = next(c for c in cits if c.article_key == '제3조' and c.law_name == '보수규정')
    assert c.relation_type == 'benchmark'
    assert c.target_kind == 'regulation'


def test_alias_table():
    """`(이하 "법"이라 한다)`·`같은 법 시행령(이하 "영"이라 한다)` 두 형태를 모두 푼다."""
    key = ('conflict_prevention_rule', '이해충돌 방지제도 운영세칙 (2025년 1월 1차 개정).pdf')
    parsed = parse(config.DATA / key[0] / key[1])
    doc = ' '.join(a['text'] for a in parsed['articles'].values())
    aliases = alias_table(doc)
    assert aliases.get('법') == '공직자의 이해충돌 방지법'
    assert aliases.get('영') == '공직자의 이해충돌 방지법 시행령'


def test_no_self_citation(extracted):
    """자기 규정 이름을 가리킨 것은 연결이 아니다."""
    for (reg_id, _), cits in extracted.items():
        own = config.REGULATIONS[reg_id]['name']
        assert not [c for c in cits if c.target_kind == 'regulation' and c.law_name == own]


def test_vocabulary_resolves_spaced_names():
    """띄어쓰기가 흔들려도 같은 법령으로 본다 (원문은 줄바꿈 때문에 공백이 사라지기도 한다)."""
    assert canonical_law('자본시장과 금융투자업에 관한 법률 시행령') == \
        '자본시장과 금융투자업에 관한 법률 시행령'
    assert canonical_law('공공기관의운영에관한법률') == '공공기관의 운영에 관한 법률'
    assert canonical_law('한국투자공사법') == '한국투자공사법'
    assert canonical_law('그런법은없다') is None
    assert '공직자의 이해충돌 방지법' in vocabulary()['laws']


def test_split_hang():
    assert split_hang('제1조(목적) 본문만 있다.') == [(0, '제1조(목적) 본문만 있다.')]
    got = split_hang('제5조(연차휴가) ①첫째 항이다.②둘째 항이다.')
    assert [h for h, _ in got] == [0, 1, 2]
    assert got[1][1] == '①첫째 항이다.'
    # 번호가 순서대로가 아니면(본문에 동그라미가 다른 뜻으로 쓰인 경우) 자르지 않는다
    assert len(split_hang('어떤 조문 ③만 나온다')) == 1
