"""용어 일괄 치환 탐지 — 법령이 바꾼 말을 내규가 받아썼는지 (갈래 A·B 공용, B17).

목적: 법령 개정이 **여러 조문에 걸쳐 용어를 한꺼번에 바꾸는** 경우를 잡는다. 수치가 아니라 말이
     바뀌므로 규범 요소 비교(`link/norms.py`)로는 보이지 않는다. G3가 그 경우다 —
     보안업무규정이 `비밀취급 인가` → `비밀·암호자재취급 인가`로 일괄 치환했고, KIC 보안세칙은
     제14조만 새 용어를 쓰고 나머지는 옛 표현에 머물러 있다.
사용: `from kic_agent.link import terms`
      `terms.drifted_terms(옛_법령_전문, 새_법령_전문)` -> ['암호자재취급인가', ...]
      `terms.anchor_of(용어, 옛_빈도, 내규_단위들)` -> (앵커, 새_용어_조문, 옛_표현_조문)
입력: 법령 두 버전의 전문, `semantic.reg_units()` 로 꺼낸 내규 단위 목록
출력: 급증 용어 목록 / 앵커와 조문 분류

**왜 공용 모듈인가 (B17)**: 이 검사는 처음에 `branches/b_reg_change.py` 안에만 있었다.
그래서 **같은 사례를 갈래 B로는 잡고(G3b ✅) 갈래 A로는 못 잡았다**(#023) — 갈래 A의
wording 분기는 규범 요소(수치)만 비교하고, 보안세칙·보안업무규정에는 숫자가 없다.
검사를 갈래와 분리해 두면 어느 갈래든 '어떤 검사를 쓸지'만 고르면 된다.

**두 갈래가 '옛 법령'을 고르는 방식이 다르다.**
  갈래 A: `change.old` vs `change.new` — 그 개정 자체가 치환이므로 **정확한 쌍**이 이미 있다.
  갈래 B: 내규 버전 시점에서 `months` 전 버전과 견준다 — 치환이 과거에 일어났고 내규가 아직
          안 따라온 상태를 보기 때문이다. 직전 버전만 보면 놓친다(보안업무규정 치환은
          2020-02-15인데 2021-03 시점의 직전 버전은 2020-08-05 자구 변경이다, #021).
"""
from __future__ import annotations

import hashlib
import json
import re

from .. import config
from . import norms, semantic

# 복합명사 집계 캐시. 같은 법령 버전 전문을 재생 중에 수십 번 다시 센다 — Kiwi 형태소 분석이
# 전문 하나에 수 초 걸려 갈래 A 재생이 10분을 넘겼다(B17 첫 실행). 내용 해시로 캐시한다.
# #021 한계에 적어 둔 '법령 버전별 복합명사 집계 디스크 캐시'가 이것이다.
_CACHE_DIR = config.ANALYSIS / 'term_cache'
_MEM: dict[str, dict[str, int]] = {}

# KIC가 **될 수 없는 주체**를 가리키는 말. 이런 말이 든 용어는 받아쓸 대상이 아니다.
#
# 처음에 이 걸러내기가 없어서 `안전부장관은`·`중앙행정기관등`·`기록유산센터` 같은 것이
# 새 용어로 뽑혔다(#021). 법령이 정부 조직 이름을 바꾸면 그게 '새 용어'로 보이지만,
# KIC 내규가 받아쓸 말이 아니다.
ACTOR_WORDS = ('장관', '행정기관', '정보원', '대통령', '지방자치', '국회', '법원',
               '위원회', '검찰', '경찰', '교육감', '도지사', '시장', '군수', '구청장',
               '센터', '청장', '처장', '원장')

NOUN_TAGS = ('NNG', 'NNP', 'SL', 'SN')


def nospace(s: str) -> str:
    return re.sub(r'\s+', '', s or '')


def jaccard3(a: str, b: str) -> float:
    """용어 정규화 후 문자 3-gram 자카드. #020의 gain·#021의 lag 가 모두 이것을 쓴다."""
    ga = set(semantic.tok_char(nospace(norms.normalize_terms(a)), 3))
    gb = set(semantic.tok_char(nospace(norms.normalize_terms(b)), 3))
    return len(ga & gb) / len(ga | gb) if (ga | gb) else 0.0


def compound_counts(text: str, min_len: int = 4, max_tok: int = 4) -> dict[str, int]:
    """이어진 명사 뭉치(복합명사) -> 등장 횟수. **디스크에 캐시한다.**

    **글자 n-gram으로는 못 쓴다.** 처음에 3~8글자 n-gram을 다 세었더니 `에해당하`·
    `장이정`·`할영구기록물관리` 같은 조각이 '새 용어'로 뽑혀 지적 8건 중 6건이
    쓰레기였다(#021). 형태소 분석으로 **명사가 연달아 온 구간**만 이어 붙이면
    `암호자재취급인가`·`국가보호장비`처럼 말이 되는 것만 남는다.

    캐시가 필요한 이유: 재생은 같은 법령 버전 전문을 날짜마다 다시 센다. Kiwi 분석이 전문
    하나에 수 초라 갈래 A 12년 재생이 10분을 넘겼다. 내용 해시로 캐시하면 처음 한 번만 센다.
    """
    if not text:
        return {}
    key = hashlib.sha1(
        f'{min_len}:{max_tok}:{text}'.encode('utf-8')).hexdigest()
    if key in _MEM:
        return _MEM[key]
    path = _CACHE_DIR / f'{key}.json'
    if path.exists():
        try:
            _MEM[key] = json.loads(path.read_text(encoding='utf-8'))
            return _MEM[key]
        except (ValueError, OSError):
            pass                      # 캐시가 깨졌으면 다시 센다
    counts = _count_compounds(text, min_len, max_tok)
    _MEM[key] = counts
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(counts, ensure_ascii=False), encoding='utf-8')
    except OSError:
        pass                          # 캐시를 못 써도 결과는 같다
    return counts


def _count_compounds(text: str, min_len: int, max_tok: int) -> dict[str, int]:
    counts: dict[str, int] = {}
    run: list[str] = []
    for tok in semantic._kiwi().tokenize(text):
        if tok.tag not in NOUN_TAGS:
            run = []
            continue
        run.append(tok.form)
        for n in range(2, max_tok + 1):
            if len(run) < n:
                continue
            term = ''.join(run[-n:])
            # '해당 외국금융투자업자' 같은 관형어로 시작하는 뭉치는 용어가 아니다
            # (#021 전체 재생에서 `해당외국금융투자`가 '새 용어'로 올라왔다)
            if term.startswith(('해당', '당해', '같은', '다음')):
                continue
            if len(term) >= min_len and not any(w in term for w in ACTOR_WORDS):
                counts[term] = counts.get(term, 0) + 1
    return counts


def drifted_terms(old_law_text: str, new_law_text: str, min_count: int = 5,
                  min_ratio: float = 2.5, limit: int = 20) -> list[str]:
    """법령이 **사용을 크게 늘린 복합명사**. 용어 일괄 치환의 흔적이다.

    처음에 '옛 전문에 **없고** 새 전문에 있는 용어'로 잡았는데 G3를 못 찾았다(#021).
    세어 보니 보안업무규정에서 `암호자재취급`은 2015년 판에도 **2회** 있었고
    2021년 판에서 **9회**로 늘었다(`암호자재`는 18 → 29회). 즉 **새로 생긴 말이 아니라
    쓰임이 급증한 말**이다. 2020-02-15 개정이 `비밀취급 인가` → `비밀·암호자재취급 인가`로
    일괄 치환하면서 기존 용어의 등장 횟수가 뛴 것이다.
    그래서 기준을 '없다/있다'에서 **빈도 비율**로 바꿨다.
    """
    new_counts = compound_counts(new_law_text)
    old_counts = compound_counts(old_law_text)
    scored = []
    for term, count in new_counts.items():
        if count < min_count:
            continue
        before = old_counts.get(term, 0)
        # 옛 판에 없던 말은 분모를 0.4로 둔다 — '없음'도 급증으로 보되 비율이 발산하지 않게
        if count / (before or 0.4) >= min_ratio:
            scored.append((term, count))
    # 긴 용어 우선 — 짧은 조각보다 뜻이 분명하다
    scored.sort(key=lambda x: (-len(x[0]), -x[1]))
    kept: list[str] = []
    for term, _ in scored:
        if not any(term in k for k in kept):
            kept.append(term)
    return kept[:limit]


def anchor_of(term: str, old_counts: dict[str, int], pool: list[semantic.Unit],
              min_old: int = 3) -> tuple[str, list[str], list[str]] | None:
    """급증 용어 `term`의 **옛 표현**을 찾아 내규 조문을 가른다 -> (앵커, 새 용어 조문, 옛 표현만 쓴 조문).

    앵커 = term 의 부분 복합명사 중 **옛 법령에서 자주 쓰였고 내규에도 있는** 것.
    `암호자재취급인가` -> 앵커 `취급인가`. 보안세칙은 제14조만 `암호자재취급인가`를 쓰고
    나머지 26개 조문은 `비밀취급인가`로 남아 있다 — 그게 G3다.

    **왜 의미 검색을 버렸나**: 처음에는 그 용어를 담은 법령 조문으로 내규를 검색해
    상위 후보에서 '용어 없는 조문'을 골랐다. 보안업무규정 제8·9조로 검색하니 KIC 제14조만
    올라오고 **정작 G3가 가리키는 제15~20조는 상위 8위 안에 없었다**(닮음 0.05~0.09).
    용어 일괄 치환은 '주제가 비슷한 조문'이 아니라 **같은 말을 쓰는 조문**에서 일어난다.
    글자로 직접 가리는 쪽이 맞다 — 근거도 '이 조문에 이 말이 있다'로 눈으로 확인된다.
    """
    subs = sorted((s for s in old_counts
                   if s != term and s in term and old_counts[s] >= min_old),
                  key=len, reverse=True)
    best = None
    for anchor in subs:
        new_arts, old_arts = [], []
        for unit in pool:
            text = nospace(unit.text)
            if term in text:
                new_arts.append(unit.key[0])
            elif anchor in text:
                old_arts.append(unit.key[0])
        if not old_arts:
            continue
        # 같은 term 에 앵커가 여럿이면 **어긋난 조문이 많은 쪽**을 고른다.
        # `암호자재`(5건)보다 `취급인가`(26건)가 일괄 치환의 범위를 제대로 짚는다.
        if best is None or len(old_arts) > len(best[2]):
            best = (anchor, sorted(set(new_arts), key=art_order),
                    sorted(set(old_arts), key=art_order))
    return best


def art_order(key: str) -> tuple[int, int]:
    """'제11조의2' -> (11, 2). 조문 키를 번호 순으로 세우는 데 쓴다."""
    m = re.match(r'제(\d+)조(?:의(\d+))?', key)
    return (int(m.group(1)), int(m.group(2) or 0)) if m else (10 ** 6, 0)


def replacement_signal(pairs: list[tuple[str, str]], n: int = 4,
                       min_units: int = 3) -> bool:
    """(옛 문구, 새 문구) 쌍들에 **일괄 치환의 흔적**이 있나 — 글자만 쓰는 싼 관문.

    `find_drift` 는 법령 **전문**에 Kiwi 형태소 분석을 돌린다. 전문을 써야 앵커가 제대로
    잡히기 때문이다(바뀐 단위만 쓰면 보안업무규정에서 앵커가 `암호자재`로 좁아져 옛 표현
    조문이 17개 → 4개로 줄고 **G3가 가리키는 제15~19조를 놓친다**). 그런데 자본시장법
    시행령처럼 긴 법령이 96개 버전이면 전문 분석 비용이 재생을 못 버틴다.

    그래서 **Kiwi를 돌리기 전에** 바뀐 단위만 글자 n-gram으로 훑어 가린다. 일괄 치환이면
    **같은 새 조각이 여러 단위에 함께 들어온다** — 보안업무규정 2020-02-15 개정은
    `비밀취급 인가` → `비밀·암호자재취급 인가`를 31개 단위에 뿌렸다. 흩어진 개별 수정은
    이 조건에 걸리지 않는다.
    """
    counts: dict[str, int] = {}
    for old, new in pairs:
        og = set(semantic.tok_char(nospace(old), n))
        for g in set(semantic.tok_char(nospace(new), n)) - og:
            counts[g] = counts.get(g, 0) + 1
            if counts[g] >= min_units:
                return True
    return False


def anchor_from_text(term: str, old_full: str, pool: list[semantic.Unit],
                     min_old: int = 3,
                     valid: set[str] | None = None
                     ) -> tuple[str, list[str], list[str]] | None:
    """`anchor_of` 와 같은 일을 하되 **옛 법령 전문에 Kiwi를 돌리지 않는다**.

    앵커 후보를 `term` 의 이어진 부분 문자열(4글자 이상)로 열거하고, 옛 전문에서의 빈도를
    `str.count` 로 센다. 복합명사 집계와 결과가 같은 앵커를 고르면서 비용이 사라진다.

    **왜 필요한가**: `anchor_of` 는 옛 전문의 복합명사 집계(`compound_counts`)를 받는다.
    자본시장법 시행령은 **101개 버전 285MB**(버전당 ~2.8MB)라 Kiwi로는 재생이 끝나지 않는다
    (200KB만 해도 6.0초). 같은 일을 `str.count` 로 하면 327KB에 **0.005초**다 — 1,000배 차이.
    보안업무규정에서 두 방식이 같은 앵커(`취급인가`, 옛 전문 17회)를 고르는 것을 확인했다.

    `valid` 를 주면 **그 집합에 있는 후보만** 쓴다. 부분 문자열은 말이 안 되는 조각
    (`융투자상`·`이사회의`)도 만들어 내므로, 실제로 쓰인 복합명사 사전으로 걸러야 한다(#024).
    """
    squeezed = nospace(old_full)
    subs = {term[i:j] for i in range(len(term)) for j in range(i + 4, len(term) + 1)}
    cands = sorted((s for s in subs
                    if s != term and squeezed.count(s) >= min_old
                    and (valid is None or s in valid)
                    and not any(w in s for w in ACTOR_WORDS)),
                   key=len, reverse=True)
    best = None
    for anchor in cands:
        new_arts, old_arts = [], []
        for unit in pool:
            text = nospace(unit.text)
            if term in text:
                new_arts.append(unit.key[0])
            elif anchor in text:
                old_arts.append(unit.key[0])
        if not old_arts:
            continue
        # `anchor_of` 와 같은 기준 — 어긋난 조문이 많은 앵커가 치환 범위를 제대로 짚는다
        if best is None or len(old_arts) > len(best[2]):
            best = (anchor, sorted(set(new_arts), key=art_order),
                    sorted(set(old_arts), key=art_order))
    return best


# 갈래 A의 용어 치환 판정에 필요한 '옛 표현에 머문 조문' 수 (#024에서 측정해 정했다).
#
# 싼 앵커(`anchor_from_text`)는 용어의 **부분 문자열**을 후보로 쓰기 때문에 `종합금융투자사업자`
# → `금융투자`, `교육청기록물관리기관` → `기록물관리` 처럼 **일반어가 앵커로 잡힌다.** 그러면 그
# 말이 든 KIC 조문이 모두 '옛 표현'으로 걸려 12년 재생에서 오탐 8건이 났다.
#
# 처음에는 '바뀐 단위에서 앵커 → 용어 교체가 몇 번 일어났나'(`replaced_count`)로 가리려 했는데
# **측정해 보니 판별력이 없었다** — 진짜 G3가 1건인데 오탐 '관할영구기록물관리'가 7건이었다.
# 대신 **옛 표현에 머문 조문 수**가 깨끗하게 갈렸다. 진짜 일괄 치환은 많은 조문을 남긴다.
#   G3(암호자재취급인가)  12개    오탐 6건  2·2·3·3·3·3개
MIN_LAG_ARTICLES_A = 5


def find_drift_cheap(pairs: list[tuple[str, str]], old_full: str,
                     pool: list[semantic.Unit],
                     min_lag_articles: int = MIN_LAG_ARTICLES_A,
                     min_count: int = 3,
                     top: int = 3) -> list[tuple[str, str, list[str], list[str]]]:
    """갈래 A용 — **큰 법령에서도 도는** 용어 치환 탐지.

    `find_drift`(갈래 B용)와 찾는 것은 같고 비용이 다르다.
      용어 찾기: 그 개정에서 **바뀐 단위만** Kiwi로 (보안업무규정 2,792자 — 전문의 1/3)
      앵커 찾기: 옛 **전문**을 `str.count` 로 (Kiwi 없음. 327KB에 0.005초 vs Kiwi 200KB에 6초)
      앵커 검증: 앵커가 **바뀐 단위에서 실제로 쓰인 복합명사**인가 (`융투자상`·`이사회의` 거르기)
      범위 검증: 옛 표현에 머문 조문이 `min_lag_articles` 개 이상인가 (위 주석)

    바뀐 단위를 쓰므로 `min_count` 를 5에서 **3으로 낮춘다** — 말뭉치가 작아 같은 용어가
    5번 나오기 어렵다. 보안업무규정에서 5로 두면 `암호자재취급`(6자)이 뽑혀 앵커가
    `암호자재`로 좁아지고 옛 표현 조문이 17 → 4개로 준다. 3으로 두면 전문 기준과 같은
    `암호자재취급인가`(8자)가 1위로 나온다.
    """
    if not pool:
        return []
    old_changed = ' '.join(o for o, _ in pairs)
    new_changed = ' '.join(n for _, n in pairs)
    # 앵커가 말이 되는지 가릴 사전. 바뀐 단위(작다)에서만 세므로 값싸다.
    real = set(compound_counts(old_changed)) | set(compound_counts(new_changed))
    found: list[tuple[str, str, list[str], list[str]]] = []
    for term in drifted_terms(old_changed, new_changed, min_count=min_count):
        hit = anchor_from_text(term, old_full, pool, valid=real)
        if hit is None or len(hit[2]) < min_lag_articles:
            continue
        found.append((term, *hit))
    found.sort(key=lambda x: -len(x[3]))
    return found[:top]


def find_drift(old_full: str, new_full: str, pool: list[semantic.Unit],
               min_lag_articles: int = 2,
               top: int = 3) -> list[tuple[str, str, list[str], list[str]]]:
    """두 법령 전문과 내규 단위 목록 -> [(용어, 앵커, 새 용어 조문, 옛 표현 조문)].

    갈래 A·B가 공통으로 쓰는 묶음. '어긋난 조문이 많은 것' 위주로 `top` 개만 돌려준다 —
    한 법령에서 용어 여러 개가 걸리면 사람이 볼 수 있는 양을 넘는다(#021).
    """
    if not pool:
        return []
    old_counts = compound_counts(old_full)
    found: list[tuple[str, str, list[str], list[str]]] = []
    for term in drifted_terms(old_full, new_full):
        hit = anchor_of(term, old_counts, pool)
        if hit and len(hit[2]) >= min_lag_articles:
            found.append((term, *hit))
    found.sort(key=lambda x: -len(x[3]))
    return found[:top]
