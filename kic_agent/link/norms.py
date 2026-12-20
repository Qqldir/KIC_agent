"""규범 요소 추출과 용어 정규화 (계획서 §4.5).

목적: 조문에서 '누가·누구에게·얼마나·어떤 양태로'를 숫자와 표현으로 뽑아, 문장이 달라도 같은
     기준인지 비교할 수 있게 한다. 준용·수치 연동 관계는 문장보다 이 값들이 결정적이다(#007 ⑤).
사용: `from kic_agent.link import norms`
      `norms.elements(text)` -> NormElements, `norms.compare(a, b)` -> 일치/차이
입력: 조문·항 본문 (KIC 내규든 법령이든)
출력: NormElements (age/period/hours/days/money/ratio/modality/subject)

완료 기준(계획서 §4.5): 휴가세칙 제18조(2024-12판)와 복무규정 제20조⑤(2024-07-02)에서
{8세 이하, 초등학교 2학년 이하, 36개월, 1일 최대 2시간}이 양쪽 모두 추출되고 일치한다.

용어 사전은 양방향이다. KIC는 '직원·사장·공사', 법령은 '공무원·행정기관의 장·공공기관'이라
같은 내용도 주체 표현이 다르다(#007 ③).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------- 용어 정규화 사전 ----------
# 왼쪽(KIC 쪽 표현 포함)을 모두 오른쪽 표준어로 바꾼다. 검색·비교 전에 양쪽에 적용한다.
TERM_MAP: dict[str, str] = {
    # 사람·기관
    '소속기관장': '기관장', '소속 기관의 장': '기관장', '행정기관의 장': '기관장',
    '행정기관장': '기관장', '소속기관의 장': '기관장', '기관의 장': '기관장', '사장': '기관장',
    '임직원': '직원', '공직자': '직원', '공무원': '직원', '여성공무원': '여성직원',
    '여직원': '여성직원', '남성공무원': '남성직원',
    '공사': '기관', '공공기관': '기관',
    # 양태
    '부여할 수 있다': '할 수 있다', '사용할 수 있다': '할 수 있다',
    '받을 수 있다': '할 수 있다', '주어야 한다': '하여야 한다', '줄 수 있다': '할 수 있다',
}

# 길이가 긴 표현을 먼저 바꿔야 '소속기관장'이 '기관장'보다 먼저 걸린다
_TERM_RE = re.compile('|'.join(re.escape(k) for k in sorted(TERM_MAP, key=len, reverse=True)))


def normalize_terms(text: str) -> str:
    """용어 사전을 적용하고 공백을 하나로 줄인다."""
    out = _TERM_RE.sub(lambda m: TERM_MAP[m.group(0)], text or '')
    return re.sub(r'\s+', ' ', out).strip()


# ---------- 조사 고르기 (판정 이유 문장용) ----------
# 숫자를 한글로 읽었을 때 종성이 있는지. '31' -> '삼십일'(ㄹ), '32' -> '삼십이'(없음).
_DIGIT_JONG = {'0': True, '1': True, '3': True, '6': True, '7': True, '8': True,
               '2': False, '4': False, '5': False, '9': False}


def has_final(word: str) -> bool:
    """마지막 글자에 종성이 있나. 조사를 고르는 데 쓴다."""
    for ch in reversed(word or ''):
        if '가' <= ch <= '힣':
            return (ord(ch) - 0xAC00) % 28 != 0
        if ch.isdigit():
            return _DIGIT_JONG[ch]
        if ch.isalnum():
            return False
    return False


def particle(word: str, pair: str = '을를') -> str:
    """끝 글자에 맞는 조사 -> `word + particle(word)`.

    `pair` 는 **(종성 있을 때, 없을 때)** 순서다: '을를'·'이가'·'은는'·'과와'·'으로/로'.
    판정 이유가 브리핑에 그대로 실리므로(계획서 §4.12) 조사가 어긋나면 눈에 띈다 —
    `제20조 제5항가 바뀌어`·`한국투자공사법률를 인용한다` 가 그렇게 나왔다(#028).
    """
    return pair[0] if has_final(word) else pair[1]


def josa(word: str, pair: str = '을를') -> str:
    """`word` 에 맞는 조사를 붙여 돌려준다."""
    return f'{word}{particle(word, pair)}'


# ---------- 규범 요소 ----------
# 나이: '만 8세 이하', '8세 이하', '5세 이하'. '만'은 붙었다 없었다 한다(KIC는 '만 8세', 법령은 '8세').
AGE = re.compile(r'(?:만\s*)?(\d+)\s*세\s*(이하|이상|미만|초과)')
# 학년: '초등학교 2학년 이하'
GRADE = re.compile(r'(초등학교|중학교|고등학교)\s*(\d+)\s*학년\s*(이하|이상|미만|초과)?')
# 기간: '36개월', '90일', '2주', '3년'
PERIOD = re.compile(r'(\d+)\s*(개월|일|주|년|년간|개월간)')
# 시간: '1일 최대 2시간', '1일 2시간', '2시간'
HOURS = re.compile(r'(?:(\d+)\s*일\s*(?:최대\s*)?)?(\d+)\s*시간')
# 금액: '196,000천원', '1천만원'
MONEY = re.compile(r'([\d,]+)\s*(천원|만원|원|억원)')
# 비율: '30%', '100분의 30', '8할'
RATIO = re.compile(r'(\d+(?:\.\d+)?)\s*%|100\s*분\s*의\s*(\d+)|(\d+)\s*할')
# 양태: 의무 / 재량 / 금지
MODALITY = [
    ('금지', re.compile(r'아니\s*된다|하여서는\s*안\s*된다|금지한다')),
    ('의무', re.compile(r'하여야\s*한다|해야\s*한다|한다\.')),
    ('재량', re.compile(r'할\s*수\s*있다')),
]


@dataclass
class NormElements:
    """조문 하나에서 뽑은 규범 요소. 값은 모두 정규화된 문자열이라 그대로 비교할 수 있다."""
    age: set[str] = field(default_factory=set)
    grade: set[str] = field(default_factory=set)
    period: set[str] = field(default_factory=set)
    hours: set[str] = field(default_factory=set)
    money: set[str] = field(default_factory=set)
    ratio: set[str] = field(default_factory=set)
    modality: set[str] = field(default_factory=set)

    FIELDS = ('age', 'grade', 'period', 'hours', 'money', 'ratio', 'modality')

    def values(self) -> set[str]:
        """모든 요소를 한 묶음으로. 교집합·차집합을 한 번에 보려고."""
        return {f'{name}:{v}' for name in self.FIELDS for v in getattr(self, name)}

    def quantities(self) -> set[str]:
        """양태를 뺀 '수치' 요소만. 자구 정비와 실질 변경을 가르는 기준이다(계획서 §4.8-2)."""
        return {f'{name}:{v}' for name in self.FIELDS if name != 'modality'
                for v in getattr(self, name)}

    def is_empty(self) -> bool:
        return not self.values()


def elements(text: str) -> NormElements:
    """조문 본문 -> 규범 요소. 용어 정규화를 먼저 적용한다."""
    t = normalize_terms(text)
    e = NormElements()
    for m in AGE.finditer(t):
        e.age.add(f'{int(m.group(1))}세{m.group(2)}')
    for m in GRADE.finditer(t):
        e.grade.add(f'{m.group(1)}{int(m.group(2))}학년{m.group(3) or ""}')
    for m in PERIOD.finditer(t):
        unit = m.group(2).replace('간', '')
        e.period.add(f'{int(m.group(1))}{unit}')
    for m in HOURS.finditer(t):
        per_day = m.group(1)
        e.hours.add((f'{int(per_day)}일당' if per_day else '') + f'{int(m.group(2))}시간')
    for m in MONEY.finditer(t):
        e.money.add(f'{m.group(1).replace(",", "")}{m.group(2)}')
    for m in RATIO.finditer(t):
        value = m.group(1) or m.group(2) or (int(m.group(3)) * 10 if m.group(3) else None)
        if value is not None:
            e.ratio.add(f'{float(value):g}%')
    for name, pattern in MODALITY:
        if pattern.search(t):
            e.modality.add(name)
    return e


@dataclass
class NormDiff:
    """두 조문의 규범 요소 비교 결과."""
    shared: set[str]
    only_a: set[str]
    only_b: set[str]

    @property
    def score(self) -> float:
        """자카드 유사도. 양쪽 다 요소가 없으면 0."""
        total = self.shared | self.only_a | self.only_b
        return len(self.shared) / len(total) if total else 0.0

    @property
    def same(self) -> bool:
        return not self.only_a and not self.only_b and bool(self.shared)


def compare(a: str | NormElements, b: str | NormElements, quantities_only: bool = False) -> NormDiff:
    """두 조문(또는 이미 뽑은 요소)의 규범 요소를 비교한다."""
    ea = a if isinstance(a, NormElements) else elements(a)
    eb = b if isinstance(b, NormElements) else elements(b)
    va = ea.quantities() if quantities_only else ea.values()
    vb = eb.quantities() if quantities_only else eb.values()
    return NormDiff(shared=va & vb, only_a=va - vb, only_b=vb - va)


# ---------- 자구 정비 판정 (계획서 §4.8-2) ----------
# 법령 개정에서 뜻을 바꾸지 않는 표현 정비. 한국투자공사법 제26조 2020-06-09 타법개정에서
# 실제로 본 것들이다(#004 사례 5, #013에서 원문 대조).
#   ①항 '직무를 수행함에 있어서'  -> '직무를 수행할 때에'
#   ②항 '보고하는 자(…)를'        -> '보고하는 사람(…)을'
#   ③항 '제24조의 규정에 의한'     -> '제24조에 따른'
#   ④항 '적합한 자이어야'          -> '적합한 사람이어야'
# 긴 표현을 먼저 바꿔야 '의 규정에 의한'이 '의한' 하나로 쪼개지지 않는다.
TIDY_PAIRS = [
    ('의 규정에 의하여', '에 따라'), ('의 규정에 의한', '에 따른'),
    ('의 규정에 따라', '에 따라'), ('의 규정에 따른', '에 따른'),
    ('규정에 의하여', '에 따라'), ('규정에 의한', '에 따른'),
    ('함에 있어서', '할 때에'), ('에 있어서', '에'),
    ('하여서는', '해서는'), ('하여야', '해야'), ('이어야', '여야'),
    ('이었던', '였던'), ('으로서', '로서'), ('에게는', '에는'),
    ('의하여', '따라'), ('의한', '따른'),
    ('자', '사람'),
]
TIDY_PAIRS.sort(key=lambda p: -len(p[0]))

# 조사 흔들림. '자' -> '사람' 처럼 말이 바뀌면 뒤따르는 조사도 함께 바뀐다('자를' -> '사람을').
# 양쪽에 똑같이 적용하므로, 조사만 다른 두 글이 같아지는 것 말고는 영향이 없다.
PARTICLES = [('으로', '로'), ('을', '를'), ('과', '와'), ('가', '이'), ('는', '은')]


# 인용 주소. '제178조', '제64조제2항제1호', '제11조의2제3항' 같은 표기를 한 덩이로 잡는다.
CITATION = re.compile(r'제\d+조(?:의\d+)?(?:제\d+항)?(?:제\d+호)?(?:제\d+목)?')
_CITE_SLOT = '\x00'


def citation_refined_only(old: str, new: str) -> bool:
    """두 문구의 차이가 **인용 주소가 더 구체화된 것뿐**인가 (B18, #025).

    법령이 어떤 조문을 항·호로 재편하면, 그 조문을 인용하던 다른 조문들의 **주소 표기가 함께
    바뀐다.** 가리키는 내용은 그대로이고 번지만 정밀해진 것이라 인용하는 쪽에는 실질 변경이 아니다.

    실제로 본 것(#025): 자본시장법 시행령 2019-08-20 일부개정에서 제64조제2항제1호의 차이가
    **`제178조에 따른` -> `제178조제1항제1호에 따른` 하나뿐**이었고(나머지는 바이트까지 같다),
    같은 개정에서 **제178조가 재편됐다**(제1항 제3·4호 삭제, '각 호의 구분에 따른' 구조로).
    이걸 실질 변경으로 보아 KIC 내부통제기준 제20조에 `needs_change` 를 냈다 — 12년 재생의
    유일한 오탐이었다(#023). KIC 제20조 문구는 7개 버전(2016-07~2026-09) 내내 그대로다.

    **번호가 서로 다른 인용은 걸러진다.** `법 제2조제6호` -> `법 제2조제3호` 처럼 다른 곳을
    가리키게 바뀐 것은 실질 변경이다(G6의 핵심). 한쪽이 다른 쪽의 **앞부분일 때만** 주소 정비로 본다.
    """
    a, b = tidy_form(old), tidy_form(new)
    ca, cb = CITATION.findall(a), CITATION.findall(b)
    if len(ca) != len(cb):
        return False
    # 인용을 모두 같은 자리표로 바꿨을 때 나머지 글이 똑같아야 한다
    if CITATION.sub(_CITE_SLOT, a) != CITATION.sub(_CITE_SLOT, b):
        return False
    changed = 0
    for x, y in zip(ca, cb):
        if x == y:
            continue
        if not (y.startswith(x) or x.startswith(y)):
            return False          # 다른 곳을 가리킨다 — 실질 변경
        changed += 1
    return changed > 0


def tidy_kind(old: str, new: str) -> str | None:
    """두 문구의 차이가 무엇인가 -> None(실질 변경) / '자구 정비' / '인용 주소 정비'.

    세 단계로 같은 모양을 만든 뒤 비교한다.
      1 규범 요소(수치)가 달라지면 바로 None — 숫자가 바뀌면 자구 정비가 아니다.
      2 `<개정 …>` 표시를 떼고 용어 사전(TERM_MAP)을 적용한다.
        복무규정 제20조④ 2024-07-02 개정이 `받을 수 있다` -> `사용할 수 있다` 하나였는데
        정비 사전에만 의존해 실질 변경으로 봤다(#013). 양태가 같은 동의 표현은 사전이 흡수한다.
        양태 자체가 바뀌면(`할 수 있다` <-> `하여야 한다`) 사전을 지나도 달라서 None이 된다.
      3 정비 사전(TIDY_PAIRS)·조사(PARTICLES)와 공백·문장부호를 지운다.
      4 그래도 다르면 **인용 주소 정비**인지 본다(B18).
    """
    diff = compare(old, new, quantities_only=True)
    if diff.only_a or diff.only_b:
        return None
    if tidy_form(old) == tidy_form(new):
        return '자구 정비'
    if citation_refined_only(old, new):
        return '인용 주소 정비'
    return None


def tidy_only(old: str, new: str) -> bool:
    """두 문구의 차이가 자구 정비(또는 인용 주소 정비)뿐인가."""
    return tidy_kind(old, new) is not None


def tidy_form(s: str) -> str:
    """자구 정비 차이를 지운 모양. 두 글을 이 모양으로 바꿔 같은지 본다."""
    s = normalize_terms(re.sub(r'<[^>]*>', '', s or ''))
    for a, b in TIDY_PAIRS:
        s = s.replace(a, b)
    for a, b in PARTICLES:
        s = s.replace(a, b)
    return re.sub(r'[\s·ㆍ,.()“”"\'’‘]', '', s)
