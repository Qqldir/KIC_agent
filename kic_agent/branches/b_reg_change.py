"""갈래 B — KIC 내규가 바뀌었을 때 상위 법령과 어긋나지 않는지 점검한다 (계획서 §4.9).

목적: 내규는 법령과 무관한 이유로도 바뀐다(#020: 바뀐 조문 101건 중 법령 유발은 10% 미만).
     그때 바뀐 조문이 연결된 법령과 어긋나지 않는지 확인한다. 갈래 A가 '법령이 바뀌었다'에서
     출발하는 것과 방향이 반대다.
사용: `from kic_agent.branches import b_reg_change`
      python -m kic_agent.branches.b_reg_change security_rule 2021-03
      python -m kic_agent.branches.b_reg_change --all
입력: data/kic.db(연결 DB, reg_units), data/law/(법령 버전별 본문)
출력: Finding 목록

판정 (계획서 §4.9)
  direct_ref  인용한 조·항·호가 그 시점 법령에 **있는가**. 없으면 번호가 밀렸거나 삭제됐다
              -> needs_change (위반 소지)
  wording     법령의 **옛 버전**에 더 가까우면 아직 안 따라온 것 -> needs_change
  benchmark   규범 요소(나이·기간·시간·금액)가 어긋나면 -> standard_gap (기준 차이)
  numeric     별표 금액 비교 -> standard_gap
  누락        법령의 기관장 의무 조문에 대응하는 내규 조문이 없으면 -> needs_change

**핵심 착상: #020의 gain을 거꾸로 쓴다.**
갈래 A에서는 '내규가 법령 쪽으로 다가갔는가'(gain)로 반영을 확인했다. 여기서는 거꾸로
'내규가 법령의 **옛** 버전에 더 가까운가'(lag)를 본다. lag > 0 이면 법령이 바뀌었는데
내규가 따라오지 않은 상태다 — G3(보안세칙 2021-03판이 옛 용어 '비밀취급인가'를 쓴다)가 그 경우다.

    lag = 닮음(KIC, 법령 직전 버전) − 닮음(KIC, 법령 그 시점 버전)
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from functools import lru_cache

from .. import config
from ..link import norms, semantic, terms
from ..parse import law_json
from ..parse.law_json import LawUnit
from ..parse.regulation_pdf import version_date
from .a_law_change import Finding, _iso

# 용어 일괄 치환 탐지는 `link/terms.py` 로 옮겼다 — 갈래 A도 같은 검사를 쓴다(B17, #023).
# 아래 이름들은 기존 호출부·테스트(`B.jaccard3`, `B.drifted_terms`)를 위해 그대로 노출한다.
nospace = terms.nospace
jaccard3 = terms.jaccard3
compound_counts = terms.compound_counts
drifted_terms = terms.drifted_terms
anchor_of = terms.anchor_of
_art_order = terms.art_order
ACTOR_WORDS = terms.ACTOR_WORDS
NOUN_TAGS = terms.NOUN_TAGS

LAG_MIN = 0.01          # 옛 버전에 이만큼 더 가까우면 '아직 안 따라왔다'로 본다 (절대 바닥)
LAG_REL_MIN = 0.18      # 그 차이가 '옛 버전과의 닮음'의 이 비율 이상이어야 뜻이 있다
NORM_GAP_MIN = 0.01     # 규범 요소가 이만큼 어긋나면 기준 차이로 본다
SAME_UNIT_MIN = 0.25    # 옛·새 법령 문구가 이만큼은 닮아야 '같은 규정의 두 모습'으로 본다

# 내규가 따라 쓸 대상이 **아닌** 법령 조문. 제목으로 가린다 (#032).
# 벌칙·과태료는 형량을 정하는 조항이라 내규가 베끼지 않는다 — 이해충돌방지법 제27조(벌칙)의
# '7년 이하의 징역'과 KIC 제11조의 '임직원이 아니게 된 날부터 3년'을 **둘 다 숫자라는 이유로**
# 맞대어 '기준이 다르다'를 냈다. 숫자의 뜻이 다르다.
NOT_BENCHMARK_TITLES = ('벌칙', '과태료', '양벌규정', '벌칙 적용')

# 의무 조문과 내규 조문이 이만큼 같은 복합명사를 쓰면 '대응 조문이 있다'로 본다 (#032).
# 2로 둔 이유: 1이면 '공공기관'·'보안조치' 하나만 겹쳐도 통과해 진짜 공백(G4b 법 제21·22조)을
# 놓친다. 3이면 보안세칙 제17조②(`비밀취급인가`·`보안조치` 두 개 공유)를 못 잡는다.
MIN_SHARED_TERMS = 2

# 누락 탐지에서 **KIC가 지는 의무**로 볼 주체. 갈래 C의 `duty_subjects` 보다 좁다.
#
# 처음에 갈래 C와 같은 목록('기관의 장' 포함)을 썼더니 보안세칙 하나에서 신설 필요가
# 40건 나왔다(#021). 보안업무규정의 의무 주체는 `중앙행정기관등의 장`·`국가정보원장`이고
# **KIC가 지는 의무가 아니다**. '기관의 장'이 그걸 다 끌어왔다.
# 공공기관 전체를 대상으로 하는 법만 남긴다 — 이해충돌방지법 제21·22조가 `소속기관장은`이고
# 보안업무규정 제7조②는 `기관의 장은`이라, 이 구분이 G4만 남기고 노이즈를 떨어낸다.
KIC_DUTY_SUBJECTS = ('소속기관장', '소속 기관의 장', '공공기관의 장', '기금관리주체의 장')


# ---------- 법령 쪽 꺼내기 ----------

def law_version_at(law_name: str, as_of: str):
    """그 시점 시행 버전. 없으면 **가장 이른 시행 예정 버전**.

    내규가 법 시행에 앞서 제정되는 일이 흔하다 — 이해충돌 세칙 2022-05판이 법 시행일
    2022-05-19보다 먼저다. 그때 '버전 없음'으로 건너뛰면 점검 자체가 안 돌고,
    인용 깨짐 검사는 37건 전부 오탐이 됐다(#021).
    """
    key = as_of.replace('-', '')
    version = law_json.version_on(law_name, key)
    if version is not None:
        return version
    later = sorted(v for v in law_json.versions(law_name) if v[0] > key)
    return law_json.load(later[0][2]) if later else None


def law_unit_at(law_name: str, jo: int, jo_branch: int, hang: int | None, ho: int | None,
                as_of: str) -> tuple[LawUnit | None, str]:
    """그 시점에 시행 중이던 법령 버전의 조문 단위 -> (단위, 시행일).

    항·호 지정이 없으면 그 조문의 모든 단위를 이어 붙인 가상 단위를 만든다.

    **아직 시행 전이면 가장 이른 버전으로 본다.** 이해충돌 세칙 2022-05판을
    2022-05-15로 점검하니 이해충돌방지법 시행일이 2022-05-19여서 '그 시점 버전 없음'이
    되고, 인용 37건이 모두 '인용이 깨졌다'로 나왔다(#021). 내규가 법 시행에 **앞서**
    제정되는 것은 정상이다 — 그때는 곧 시행될 버전과 견주는 것이 맞다.
    돌려주는 시행일이 as_of 보다 뒤면 호출한 쪽이 '시행 예정'으로 알 수 있다.
    """
    version = law_version_at(law_name, as_of)
    if version is None:
        return None, ''
    units = [u for u in version.units_of_article(jo, jo_branch)
             if (hang is None or u.hang == hang) and (ho is None or u.ho == ho)]
    if not units:
        return None, version.effective
    if len(units) == 1:
        return units[0], version.effective
    merged = LawUnit(jo=jo, jo_branch=jo_branch, hang=hang or 0, ho=ho or 0,
                     text=' '.join(u.text for u in units), jo_title=units[0].jo_title)
    return merged, version.effective


@lru_cache(maxsize=512)
def article_history(law_name: str, jo: int, jo_branch: int
                    ) -> tuple[tuple[str, tuple[tuple[int, int, str], ...]], ...]:
    """한 조문의 **버전별 문구**을 한 번만 읽어 둔다 -> ((시행일, ((항, 호, 본문), …)), …).

    **왜 이 캐시가 필요한가** (B21, #026): `previous_law_text` 가 '그 시점보다 앞선 버전 중
    문구가 다른 가장 최근 것'을 찾으려고 버전을 거슬러 읽는다. 그 조문이 오래 안 바뀌었으면
    **버전을 전부 읽고서야 "바뀐 적 없음"을 알 수 있다** — 자본시장법 제288조가 그 경우로
    호출 한 번에 80개 버전(버전당 2.8MB)을 읽었다.

    조문 단위로 이력을 모아 두면 그 비용을 **(법령, 조) 쌍마다 한 번만** 치른다. 내규 54개
    버전을 전부 점검하는 `--all` 은 같은 조문을 수십 번 다시 묻기 때문에 효과가 크다.
    문구만 담으므로 메모리는 작다(LawVersion 전체를 들고 있지 않는다).
    """
    out = []
    for eff, _, path in law_json.versions(law_name):
        units = law_json.load(path).units_of_article(jo, jo_branch)
        out.append((eff, tuple((u.hang, u.ho, u.body) for u in units)))
    return tuple(out)


def _article_exists(law_name: str, jo: int, jo_branch: int, as_of: str) -> bool:
    """그 시점 법령에 **그 조문 자체**가 있나 (항·호는 묻지 않는다)."""
    version = law_version_at(law_name, as_of)
    return bool(version and version.units_of_article(jo, jo_branch))


def previous_law_text(law_name: str, jo: int, jo_branch: int, hang: int | None,
                      ho: int | None, as_of: str) -> tuple[str, str]:
    """그 시점 버전 **직전**에 쓰였던 문구 -> (문구, 그 버전 시행일).

    법령이 바뀌었는데 내규가 안 따라온 것을 가리려면 '바뀌기 전 문구'가 있어야 한다.

    **뒤에서부터 찾아 첫 번째에서 멈춘다.** 찾는 것은 '앞선 버전 중 문구가 다른 **가장 최근**
    것'이므로 앞에서부터 전부 볼 필요가 없다. 조문 이력은 `article_history` 가 캐시한다.
    """
    key = as_of.replace('-', '')
    current, cur_eff = law_unit_at(law_name, jo, jo_branch, hang, ho, as_of)
    if current is None:
        return '', ''
    limit = cur_eff or key
    for eff, units in reversed(article_history(law_name, jo, jo_branch)):
        if eff >= limit:
            continue
        picked = [body for h, o, body in units
                  if (hang is None or h == hang) and (ho is None or o == ho)]
        if picked:
            text = ' '.join(picked)
            if text and text != current.body:
                return text, eff
    return '', ''


# ---------- 내규 쪽 꺼내기 ----------

def reg_article_text(conn: sqlite3.Connection, reg_id: str, version: str,
                     article_key: str) -> str:
    rows = conn.execute(
        'SELECT text FROM reg_units WHERE reg_id = ? AND version_date = ? '
        'AND article_key = ? ORDER BY hang', (reg_id, version, article_key)).fetchall()
    return ''.join(r['text'] for r in rows)


def links_for_article(conn: sqlite3.Connection, reg_id: str,
                      article_key: str) -> list[sqlite3.Row]:
    return conn.execute(
        'SELECT * FROM links WHERE reg_id = ? AND article_key = ? AND status != ? '
        "AND target_kind = 'law'", (reg_id, article_key, 'rejected')).fetchall()


# ---------- 판정 ----------

def check_link(link: sqlite3.Row, reg_text: str, as_of: str) -> Finding | None:
    """연결 하나를 점검한다. 문제가 없으면 no_impact, 있으면 그 종류에 맞는 판정."""
    jo, branch = link['jo'], link['jo_branch'] or 0
    if jo is None:
        return None                      # 법 전체 인용은 점검할 대상이 없다
    hang, ho = link['hang_law'], link['ho_law']
    unit, law_eff = law_unit_at(link['law_name'], jo, branch, hang, ho, as_of)
    label = _label(jo, branch, hang, ho)
    common = dict(branch='B', reg_id=link['reg_id'], article_key=link['article_key'],
                  hang=link['hang'] or 0, relation_type=link['relation_type'],
                  law_name=link['law_name'], law_unit=label, link_method=link['method'],
                  due_date='', evidence_reg=[reg_text[:400]])

    pending = bool(law_eff) and law_eff > as_of.replace('-', '')
    note = f' (내규가 법 시행({law_eff})보다 먼저 제정돼 시행 예정 버전과 견줬다)' if pending else ''

    # ① 참조한 단위가 그 시점 법령에 없다 — 번호가 밀렸거나 삭제됐다
    if unit is None:
        if not law_eff:
            return None                  # 받아 둔 버전이 없다 — 판정할 근거가 없다
        # **조문은 있는데 항 구조만 없는 경우는 깨진 것이 아니다.** 옛 법령 JSON은 항을 나누지
        # 않고 조문내용에 통으로 담은 것이 있다 — 공사법 제26조가 2016-07-12 시점에 (항,호)=
        # [(0,0)] 하나뿐이라 '제26조 제1항이 없다'가 나왔다(#032). 실제로는 ①~④이 있다.
        if hang and _article_exists(link['law_name'], jo, branch, as_of):
            return Finding(
                verdict='no_impact', confidence=0.5,
                rationale=f'{norms.josa(link["article_key"], "이가")} 인용하는 '
                          f'{link["law_name"]} 제{jo}조는 그 시점 법령({law_eff})에 있다. '
                          f'항 구분이 없는 옛 판이라 항 단위로 맞대지 못했을 뿐이다.' + note,
                **common)
        return Finding(verdict='needs_change', confidence=0.8,
                       rationale=f'{norms.josa(link["article_key"], "이가")} 인용하는 {link["law_name"]} '
                                 f'{norms.josa(label, "이가")} {as_of} 시점 법령({law_eff})에 없다. '
                                 f'조문 번호가 밀렸거나 삭제됐을 수 있다 — 인용이 깨진 상태다.'
                                 + note,
                       **common)
    common['evidence_law'] = [unit.text[:400]]
    relation = link['relation_type']

    # ② 법령의 옛 버전에 더 가까우면 아직 안 따라왔다 (G3)
    #
    # **관계 유형을 가리지 않고 본다.** 처음엔 wording·direct_ref 에만 걸었다가 G3를
    # 놓쳤다(#021). 보안세칙 제14조 ↔ 보안업무규정 제8·9조 연결은 relation_type 이
    # benchmark 여서 규범 요소 비교로만 갔고, G3는 **용어 불일치**
    # (비밀취급인가 → 비밀·암호자재취급인가)라 숫자가 없어 그냥 통과했다.
    # 문구가 뒤처진 것은 관계 유형과 무관하게 봐야 한다.
    # 다만 **판정 등급은 관계에 따라 나눈다** — 참조·차용은 위반 소지, 준용은 기준 차이.
    #
    # 그리고 **옛 문구와 새 문구가 같은 규정의 두 모습일 때만** 견준다. 번호만 같고 내용이
    # 통째로 바뀐 경우(조문 이동·전부개정)에는 lag 이 뜻 없는 잡음이다 — 보안세칙 제42조 ↔
    # 보안업무규정 제22조②가 그랬다(옛·새 닮음 0.03, lag 0.011로 간신히 문턱을 넘어
    # 음성 55건에서 유일한 헛경보였다. #021). 진짜 사례인 제36조 ↔ 제18조는 0.69다.
    prev_text, prev_eff = previous_law_text(link['law_name'], jo, branch, hang, ho, as_of)
    if prev_text and jaccard3(prev_text, unit.body) < SAME_UNIT_MIN:
        prev_text = ''
    if prev_text:
        to_old = jaccard3(reg_text, prev_text)
        lag = to_old - jaccard3(reg_text, unit.body)
        # **lag 는 절대값이 아니라 비중으로 본다.** 0.01 문턱으로는 목적 조문처럼 애초에
        # 법령 문구를 베끼지 않는 조문이 걸린다 — 내부통제기준 제1조 ↔ 공사법 제26조는
        # lag 0.025, 임원보수규정 제1조 ↔ 근로기준법 제1조는 0.014였다(#021 전체 재생).
        # 옛 버전과의 닮음 중 **몇 할이 옛 쪽에만 걸리는지**로 보면 눈금이 또렷해진다.
        #   진짜 G3 제36조 0.235  /  오탐 0.084·0.132·0.149
        if lag >= LAG_MIN and lag / max(to_old, 1e-9) >= LAG_REL_MIN:
            strict = relation in ('wording', 'direct_ref')
            return Finding(
                verdict='needs_change' if strict else 'standard_gap',
                confidence=0.75 if strict else 0.65,
                rationale=(f'KIC {link["article_key"]}의 문구가 {link["law_name"]} {label}의 '
                           f'**옛 버전({prev_eff} 시행)**에 더 가깝다(차이 {lag:.2f}). '
                           f'법령이 {law_eff}에 바뀌었는데 내규가 따라오지 않은 상태다.'),
                draft_text=f'현행(KIC): {reg_text[:250]}\n개정(법령 {law_eff}): '
                           f'{unit.body[:250]}', **common)

    # ③ 준용·수치: 규범 요소가 어긋나면 기준 차이
    #
    # **두 가지를 먼저 뺀다** (#032의 원문 대조에서 오탐 4건이 여기서 나왔다).
    #   벌칙·과태료 조문   형량을 정하는 조항이라 내규가 따라 쓰지 않는다
    #   KIC에 수치가 없음  '기준이 다르다'가 아니라 **상위 규범에 위임**한 것이다 —
    #                      이해충돌 세칙 제3조 "법 제2조제6호에 따른 자를 말한다",
    #                      위탁자산 평가세칙 제15조 "부동산은 지침에 의하여 평가한다"가 그렇다.
    #                      변형 시험(36개월→24개월)은 양쪽에 수치가 있어 그대로 걸린다.
    if relation in ('benchmark', 'numeric')             and (unit.jo_title or '') not in NOT_BENCHMARK_TITLES:
        diff = norms.compare(reg_text, unit.body, quantities_only=True)
        if diff.only_b and diff.only_a and diff.score < 1.0 - NORM_GAP_MIN:
            return Finding(
                verdict='standard_gap', confidence=0.7,
                rationale=(f'KIC {link["article_key"]}와 {link["law_name"]} {label}의 기준이 '
                           f'다르다. 법령에만 있는 것: {sorted(diff.only_b)} / '
                           f'KIC에만 있는 것: {sorted(diff.only_a)}. 준용 관계이므로 법적 위반은 '
                           f'아니지만 따라갈지 판단이 필요하다.'),
                draft_text=f'현행(KIC): {reg_text[:250]}\n법령({law_eff}): {unit.body[:250]}',
                **common)

    return Finding(verdict='no_impact', confidence=0.6,
                   rationale=f'KIC {link["article_key"]}와 {link["law_name"]} {label}'
                             f'({law_eff} 시행)에 어긋나는 점이 없다.', **common)


def term_drift(conn: sqlite3.Connection, reg_id: str, version: str, as_of: str,
               months: int = 60,
               min_lag_articles: int = terms.MIN_LAG_ARTICLES_A) -> list[Finding]:
    """법령이 바꾼 용어를 내규가 받아썼는지 본다 (G3).

    **왜 조문별 lag 검사로는 부족한가**: G3는 '여러 조문에 걸친 용어 일괄 변경'이다(#001).
    보안세칙 제15~20조에는 연결이 없어서 점검 대상에 들어오지 않았고, 연결이 있는 제14조는
    이미 `암호자재`를 받아써서 lag 이 음수였다(#021). 그래서 **연결이 없어도 도는** 검사가
    따로 필요하다.

    **시간 창이 핵심이다.** 직전 버전만 보면 안 된다 — 보안업무규정의 용어 변경은
    2020-02-15인데 2021-03 시점의 직전 버전은 2020-08-05(사소한 자구 변경)다.
    그래서 `months` 전 시점의 버전과 견준다(기본 5년).

    판정은 두 등급이다.
      내규가 **일부 조문에만** 새 용어를 쓴다 -> needs_change (내규 안에서 말이 엇갈린다)
      내규가 **아무 조문에도** 안 쓴다       -> standard_gap (아직 손대지 않았다)

    **옛 표현 조문이 `min_lag_articles` 개 이상일 때만 낸다.** 처음엔 2로 뒀다가 원문 대조에서
    오탐 6건이 전부 여기서 나왔다(#032) — `주투자대상기업` -> 앵커 `투자대상`,
    `공모부동산투자회사` -> `투자회사`, `관할영구기록물관리` -> `기록물관리` 처럼 **일반어가
    앵커로 잡힌** 경우다. 법령이 그 말을 바꾼 것이 아니라 **새 분류를 추가**한 것이라
    걸린 조문이 2~3개로 적다. 진짜 일괄 치환은 많이 남긴다 — G3는 17개(2021-03판), 12개(2023-03판).
    갈래 A가 #024에서 같은 이유로 고른 문턱(`terms.MIN_LAG_ARTICLES_A`)을 그대로 쓴다.
    """
    law_names = [r['law_name'] for r in conn.execute(
        'SELECT DISTINCT law_name FROM links WHERE reg_id = ? AND status != ? '
        "AND target_kind = 'law' AND law_id IS NOT NULL", (reg_id, 'rejected'))]
    pool = semantic.reg_units(reg_id, version, strict=True)
    if not law_names or not pool:
        return []
    y, m = int(as_of[:4]), int(as_of[5:7])
    total = y * 12 + m - months
    past = f'{total // 12:04d}{total % 12 or 12:02d}15'
    out: list[Finding] = []
    for law_name in law_names:
        now = law_version_at(law_name, as_of)
        then = law_json.version_on(law_name, past)
        if now is None or then is None or now.effective == then.effective:
            continue
        old_full = ' '.join(u.body for u in then.units)
        new_full = ' '.join(u.body for u in now.units)
        # 급증 용어 찾기 + 앵커로 조문 가르기는 `link/terms.py` 공용 함수가 한다(B17).
        found = terms.find_drift(old_full, new_full, pool, min_lag_articles)
        for term, anchor, new_arts, old_arts in found:
            carrier = next((u for u in now.units if term in nospace(u.body)), None)
            partial = bool(new_arts)
            out.append(Finding(
                branch='B', reg_id=reg_id, article_key=', '.join(old_arts[:8]),
                hang=0, verdict='needs_change' if partial else 'standard_gap',
                relation_type='wording', law_name=law_name,
                law_unit=f'용어 "{term}"' + (f' ({carrier.label})' if carrier else ''),
                confidence=0.7 if partial else 0.55,
                link_method='term_drift', due_date='',
                evidence_law=[carrier.text[:400]] if carrier else [],
                evidence_reg=[next(u.text[:400] for u in pool
                                   if anchor in nospace(u.text))],
                rationale=(
                    f'{law_name}이 {then.effective}~{now.effective} 사이에 '
                    f'**"{term}"**로 용어를 바꿨다. '
                    + (f'{config.REGULATIONS[reg_id]["name"]} {version}판은 '
                       f'{", ".join(new_arts)}에서만 새 용어를 쓰고 '
                       f'나머지 {len(old_arts)}개 조문은 아직 **"{anchor}"** 표현이다'
                       if partial else
                       f'{config.REGULATIONS[reg_id]["name"]} {version}판은 '
                       f'아직 어느 조문도 그 용어를 쓰지 않고 {len(old_arts)}개 조문이 '
                       f'**"{anchor}"** 표현에 머물러 있다')
                    + f' ({", ".join(old_arts[:8])}'
                      f'{" 등" if len(old_arts) > 8 else ""}). 용어 일괄 반영이 필요하다.'),
                draft_text=f'법령({now.effective}): '
                           f'{(carrier.body if carrier else "")[:250]}'))
    return out


LAW_OF_DECREE = re.compile(r'[「<]?법[」>]?\s*제(\d+)조')


def _delegated_cover(law_name: str, duty_body: str,
                     covered: set[tuple[str, int]]) -> bool:
    """시행령·시행규칙 조문이 **모법의 어느 조문을 받은 것인지** 보고 대응 여부를 넘겨 판단한다.

    시행령 조문은 거의 다 `법 제7조제1항에 따라 …`로 시작한다. 모법 제7조를 내규가
    이미 받고 있으면 그 시행령 조문도 받고 있는 것이다 — 이것을 안 보면 이해충돌 세칙에서
    시행령 쪽 '신설 필요'가 13건 더 붙었다(#021).
    """
    if not law_name.endswith(('시행령', '시행규칙')):
        return False
    parent = re.sub(r'\s*(시행령|시행규칙)$', '', law_name)
    return any((parent, int(m.group(1))) in covered
               for m in LAW_OF_DECREE.finditer(duty_body))


def missing_duties(conn: sqlite3.Connection, reg_id: str, version: str,
                   as_of: str, topk: int = 3) -> list[Finding]:
    """연결된 법령의 기관장 의무 조문 중 대응하는 내규 조문이 없는 것 (G4b).

    이해충돌 세칙 2022-05 제정판에 법 제21·22조(위법한 직무처리 조치·부당이득 환수)에
    대응하는 조문이 없는 것이 이 경우다. 갈래 C의 2단계와 같은 역검색을 쓰되,
    **이미 연결이 있는 법령**만 본다(새 법령은 갈래 C 소관).
    """
    from .c_new_law import duty_units
    # **명시적 인용으로 조문 번호까지 집어 준 법령만** 본다.
    # 그렇지 않으면 그 내규가 담당하지 않는 영역까지 '신설 필요'가 나온다(#021) —
    # 보안세칙에 대해 공공기록물법 조문 3건이 나왔는데, 기록물 관리는 보안세칙이 아니라
    # 따로 있어야 할 규정의 몫이고 우리는 그 규정을 받지 않았다(데이터 공백에서 온 오탐).
    # 조문 번호를 집어 인용했다는 것은 KIC가 그 법을 따른다고 스스로 밝힌 것이다.
    law_names = [r['law_name'] for r in conn.execute(
        'SELECT DISTINCT law_name FROM links WHERE reg_id = ? AND status != ? '
        "AND target_kind = 'law' AND law_id IS NOT NULL AND method = 'explicit' "
        'AND jo IS NOT NULL', (reg_id, 'rejected'))]
    if not law_names:
        return []
    pool = semantic.reg_units(reg_id, version, strict=True)
    if not pool:
        return []
    live = {u.key[0] for u in pool}
    # **그 버전에 살아 있는 조문이 인용한 법 조문은 '대응이 있다'로 본다.**
    #
    # 의미 검색만으로 가리면 짝이 있는데도 신설 필요가 나온다(#021: 이해충돌 세칙에서
    # 15건 중 6건이 그랬다 — 법 제7조는 세칙 제5조, 법 제8조는 세칙 제6조, 법 제9조는
    # 세칙 제7조가 받고 있는데 상위 3위 안에 안 올라왔다).
    # 내규가 `법 제7조에 따른 조치`라고 적어 둔 것이 제일 확실한 대응 증거다.
    # `links` 는 최신판 기준이므로 **그 버전에 있는 조문의 인용만** 센다 —
    # 법 제21·22조를 받는 세칙 제14·15조는 2025-01 신설이라 2022-05판에는 없고,
    # 그래서 G4가 제대로 남는다.
    covered = {(r['law_name'], r['jo']) for r in conn.execute(
        'SELECT DISTINCT law_name, jo, article_key FROM links WHERE reg_id = ? '
        "AND status != ? AND method = 'explicit' AND jo IS NOT NULL", (reg_id, 'rejected'))
        if r['article_key'] in live}
    retriever = semantic.default_retriever()
    retriever.fit([u.context for u in pool])
    # 의미 검색이 못 찾는 대응 조문을 **복합명사 겹침**으로 한 번 더 본다 (#032).
    # 보안업무규정 제24조②(비밀취급 인가를 받지 않은 사람에게 열람·취급하게 할 때의 보안조치)에
    # 대해 KIC 보안세칙 제17조②(인가가 불가능할 때 서약서 징구 + 보안조치)가 **대응 조문인데**
    # 상위 3위 안에 안 올라와 '신설 필요'가 5개 판에 반복해 나왔다. 두 글이 공유하는 말
    # (`비밀취급인가`·`보안조치`)으로 가리면 잡힌다 — #021 ⑤에서 용어 치환에 의미 검색을 버리고
    # 앵커(글자 매칭)를 쓴 것과 같은 이유다.
    pool_terms = [set(terms.compound_counts(u.text)) for u in pool]
    out: list[Finding] = []
    gaps: dict[tuple[str, int, int], list] = {}
    for law_name in law_names:
        version_obj = law_version_at(law_name, as_of)
        if version_obj is None:
            continue
        for duty in duty_units(version_obj):
            # KIC가 지는 의무인지 먼저 가린다 (위 KIC_DUTY_SUBJECTS 주석 참고)
            if not any(s in duty.body for s in KIC_DUTY_SUBJECTS):
                continue
            if (law_name, duty.jo) in covered or _delegated_cover(law_name, duty.body,
                                                                 covered):
                continue
            hits = semantic.search(duty.body, pool, retriever, topk, fitted=True)
            matched = [u for _, u in hits
                       if semantic.rule_relation(u.text, duty.body)[0] != 'none']
            if matched:
                continue
            duty_terms = set(terms.compound_counts(duty.body))
            if duty_terms and any(len(duty_terms & pt) >= MIN_SHARED_TERMS
                                  for pt in pool_terms):
                continue                 # 같은 말을 쓰는 조문이 있다 — 대응이 있는 것으로 본다
            best = hits[0][1] if hits else None
            gaps.setdefault((law_name, duty.jo, duty.jo_branch),
                            []).append((duty, best))
    # **한 조문의 항을 여러 건으로 내지 않는다.** 법 제22조①②는 같은 '부당이득 환수'
    # 하나를 신설하라는 말이다. 항별로 내면 같은 지적이 두 번 나온다(#021).
    for (law_name, jo, jo_branch), items in gaps.items():
        duties = [d for d, _ in items]
        best = next((b for _, b in items if b), None)
        label = _label(jo, jo_branch, None, None)
        hangs = sorted({d.hang for d in duties if d.hang})
        where = f'{label}' + (f' 제{"·".join(str(h) for h in hangs)}항' if hangs else '')
        out.append(Finding(
            branch='B', reg_id=reg_id, article_key='', hang=0,
            verdict='needs_change', relation_type='wording', law_name=law_name,
            law_unit=where, confidence=0.6, link_method='semantic', due_date='',
            evidence_law=[d.text[:300] for d in duties[:3]],
            evidence_reg=[best.text[:300]] if best else [],
            rationale=(f'{law_name} {where}({duties[0].jo_title})가 기관장에게 의무를 '
                       f'지우는데 {config.REGULATIONS[reg_id]["name"]} {version}판에 '
                       f'대응하는 조문이 없다. 조문 신설이 필요하다. '
                       f'(가장 가까운 것: {best.label if best else "없음"})')))
    return out


def analyze(conn: sqlite3.Connection, reg_id: str, version: str, as_of: str | None = None,
            articles: list[str] | None = None,
            text_override: dict[str, str] | None = None,
            check_missing: bool = True) -> list[Finding]:
    """내규 한 버전을 점검한다.

    `articles` 를 주면 그 조문만(= 그 버전에서 바뀐 조문). 안 주면 연결이 있는 조문 전부.
    `text_override` 는 변형 시험용이다 — 조문 문구를 바꿔 넣어 잡아내는지 본다(계획서 §4.9).
    """
    as_of = as_of or f'{version}-15'
    keys = articles or [r['article_key'] for r in conn.execute(
        'SELECT DISTINCT article_key FROM links WHERE reg_id = ? AND status != ? '
        "AND target_kind = 'law'", (reg_id, 'rejected'))]
    out: list[Finding] = []
    for article_key in sorted(set(keys)):
        reg_text = (text_override or {}).get(article_key) or \
            reg_article_text(conn, reg_id, version, article_key)
        if not nospace(reg_text):
            continue
        for link in links_for_article(conn, reg_id, article_key):
            finding = check_link(link, reg_text, as_of)
            if finding:
                out.append(finding)
    if check_missing:
        out += missing_duties(conn, reg_id, version, as_of)
        out += term_drift(conn, reg_id, version, as_of)
    # 같은 (조문, 법령 단위)에 여러 판정이 나오면 센 것만 남긴다
    order = {'needs_change': 0, 'standard_gap': 1, 'needs_review': 2, 'no_impact': 3}
    best: dict[tuple, Finding] = {}
    for f in out:
        key = (f.reg_id, f.article_key, f.law_name, f.law_unit)
        if key not in best or order[f.verdict] < order[best[key].verdict]:
            best[key] = f
    # 판정이 본 KIC 버전을 남긴다 — 검증이 날짜로 다시 찾으면 월 경계에서 어긋난다(#031)
    for f in best.values():
        f.reg_version = version
    return sorted(best.values(), key=lambda f: (order[f.verdict], f.article_key))


def _label(jo, branch, hang, ho) -> str:
    s = f'제{jo}조' + (f'의{branch}' if branch else '')
    if hang:
        s += f' 제{hang}항'
    if ho:
        s += f' 제{ho}호'
    return s


def versions_of(reg_id: str) -> list[str]:
    return sorted(v for v in (version_date(p.name)
                              for p in (config.DATA / reg_id).glob('*.pdf')) if v)


if __name__ == '__main__':
    import sys

    from ..store import db

    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    with db.connect() as conn:
        targets = ([(r, v) for r in sorted(config.REGULATIONS) for v in versions_of(r)]
                   if '--all' in sys.argv else
                   [(args[0], args[1] if len(args) > 1 else versions_of(args[0])[-1])])
        for reg_id, version in targets:
            found = analyze(conn, reg_id, version)
            flagged = [f for f in found if f.verdict != 'no_impact']
            if not flagged and '--all' in sys.argv:
                continue
            config.say(f'\n■ {config.REGULATIONS[reg_id]["name"]} {version}판 — '
                  f'점검 {len(found)}건 / 지적 {len(flagged)}건')
            for f in flagged:
                head = f.article_key or '(신설 필요)'
                config.say(f'  [{f.verdict}] {head} ↔ {f.law_name} {f.law_unit}')
                config.say(f'      {f.rationale[:190]}')
