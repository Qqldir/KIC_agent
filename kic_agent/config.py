"""경로·환경 변수·상수.

목적: 저장소 안의 모든 모듈이 같은 경로와 같은 설정을 쓰게 한다.
사용: `from kic_agent import config` 후 `config.DATA`, `config.env('MOLEG_API_KEY')`.
입력: 저장소 루트의 `.env` (키=값, # 주석 허용). 없으면 환경 변수를 본다.
출력: 없음 (경로 상수와 조회 함수만 제공)

보안: `.env` 값(법제처 OC 키 등)은 돌려주기만 하고 화면·로그에 쓰지 않는다. CLAUDE.md '보안' 참고.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / 'data'
ANALYSIS = ROOT / 'analysis'
LAW_DIR = DATA / 'law'                  # 법제처 법령 버전별 전문 (#004)
DB_PATH = DATA / 'kic.db'               # SQLite 연결 DB (계획서 §3)
LLM_CACHE = ANALYSIS / 'llm_cache'      # LLM 응답 디스크 캐시 (계획서 §6)
BRIEFINGS = ANALYSIS / 'briefings'      # 일일 브리핑 (계획서 §4.12)

# data/ 안에서 '규정 버전 PDF 폴더'가 아닌 것 (revision_diff v2.4의 EXCLUDE)
NON_REG_DIRS = {'Board_minutes', 'law'}

# data/law/ 안에서 **법령 본문 폴더가 아닌 것.**
#   raw/        목록·probe 원본 응답
#   delegated/  lsDelegated 위임·인용 응답 캐시 (#018) — 'lsDelegated' 키이고 '법령'이 없다
#   new/        그날 공포분 캐시 (#016) — 날짜 하위 폴더 + list.json
#   _other/     법령명이 달라 걸러낸 본문 (#004) — 본문이긴 하나 대상 법령이 아니다
# 이것을 안 거르면 `store.build --reset` 이 KeyError('법령') 로 죽는다. #018에서 delegated/ 가
# 생긴 뒤 재적재를 한 번도 안 해 #030까지 드러나지 않았다.
NON_LAW_DIRS = {'raw', 'delegated', 'new'}

LAW_POOL = ROOT / 'config' / 'law_pool.json'   # 분야별 후보 법령 풀 + 법령명 어휘 (§4.6)

# 규정 폴더 이름 → 규정명·분야. 분야는 의미 검색의 후보 법령 풀을 고르는 데 쓴다(계획서 §4.6).
REGULATIONS: dict[str, dict[str, str]] = {
    'conflict_prevention_rule': {'name': '이해충돌 방지제도 운영세칙', 'field': '청렴'},
    'entrusted_asset_valu_rule': {'name': '위탁자산 평가세칙', 'field': '자산운용'},
    'exec_pay_rule': {'name': '임원보수규정', 'field': '인사노무'},
    'inner_control_stand': {'name': '내부통제기준', 'field': '지배구조'},
    'organization_rule': {'name': '직제규정', 'field': '지배구조'},
    'security_rule': {'name': '보안세칙', 'field': '보안'},
    'vacation_rule': {'name': '휴가세칙', 'field': '인사노무'},
    'work_assign_rule': {'name': '업무분장세칙', 'field': '지배구조'},
}

# 규정 소관부서 → 영향 보고서를 어느 부서에 보낼지 정하는 라우팅 (#003, brief.py).
#
# **이사회 회의록에서 확인된 것만 넣는다.** #003이 2년치 회의록 30회분에서 가린 것은 세 가지다 —
# 준법지원실(내부통제기준·윤리행동강령·이해충돌 운영세칙), 경영기획실(직제규정),
# 인사실(취업규칙·보수규정 — 둘 다 받아 둔 PDF가 없다).
# 나머지는 **세칙급이라 이사회에 올라오지 않아** 회의록으로 추적할 수 없다(#003의 핵심 관찰).
# 짐작해 채우지 않고 비워 둔다 — 브리핑에 '미확인'으로 나오는 것이 '틀린 부서로 보내기'보다 낫다.
#
# **'업무분장세칙으로 소관을 자동 생성한다'(#003 다음 단계)는 해 보니 안 된다 (#036).**
# 업무분장세칙은 부서마다 조문 하나로 분장업무를 적는데(제4~35조), 거기 나오는 내규 이름은
# **소관 표시가 아니라 업무 주제**다. '위탁자산'은 5개 부서(통합자산1·2실·채권운용실·
# 부동산투자실·투자오퍼레이션실)에 나오고, 임원보수규정·휴가세칙은 **아예 안 나온다.**
# 그래서 규정별 소관은 지금도 이사회 회의록으로 확인된 셋뿐이다.
REG_DEPT: dict[str, str] = {
    'inner_control_stand': '준법지원실',
    'conflict_prevention_rule': '준법지원실',
    'organization_rule': '경영기획실',
}

# **모든 내규 제·개정을 통할하는 부서** (#036). 소관을 몰라도 여기로 보내면 된다.
# 근거: 업무분장세칙 **제33조 제13호** '내규(서식포함)의 제정․개폐 통할 및 해석'.
# 2021년 9월판(그때는 제29조)부터 2026년 8월판까지 **문구가 같다** — 조 번호만 밀렸다.
# 이것이 '미확인'보다 나은 이유: 담당자는 어디로 보낼지를 알아야 하고, 통할 부서는 틀릴 수 없다.
REG_COORDINATOR = '준법지원실'
REG_COORDINATOR_BASIS = '업무분장세칙 제33조 제13호'

# KIC 내규 이름 → reg_id (받아 둔 PDF가 없으면 None).
# 내규끼리의 인용(업무분장세칙 제1조 → 직제규정 제3조 제4항)을 가리는 데 쓴다. 이름은 원문 표기 그대로.
# 법령에도 '규정'으로 끝나는 이름이 많아서(공무원보수규정·보안업무규정) 이 목록으로 구분한다.
KIC_REG_NAMES: dict[str, str | None] = {
    '이해충돌 방지제도 운영세칙': 'conflict_prevention_rule',
    '위탁자산 평가세칙': 'entrusted_asset_valu_rule',
    '임원보수규정': 'exec_pay_rule',
    '내부통제기준': 'inner_control_stand',
    '직제규정': 'organization_rule',
    '보안세칙': 'security_rule',
    '휴가세칙': 'vacation_rule',
    '업무분장세칙': 'work_assign_rule',
    # 원문에서 인용되지만 아직 PDF를 받지 않은 내규 (#003의 이사회 안건·본문 인용에서 확인)
    '보수규정': None,
    '인사규정': None,
    '인사세칙': None,
    '상벌세칙': None,
    '취업규칙': None,
    '윤리행동강령': None,
    '퇴직금규정': None,
    '복무규정': None,
    '위탁자산 평가지침': None,
}

# 수치 연동(relation_type='numeric')에서 맞대는 항목.
#   (reg_id, KIC 별표, 법령명, 법령 별표번호) -> {KIC 항목: 법령 항목}
# 근거: 임원보수규정 2022-03판 별표1 주석 "※사장은 매년 정무직공무원(차관) 연봉과 연계하여 조정"(#002).
# 연결 DB의 links.item_map 에 넣어 두고, 사람이 고칠 수 있게 한다.
NUMERIC_ITEMS: dict[tuple[str, str, str, str], dict[str, str]] = {
    ('exec_pay_rule', '별표1', '공무원보수규정', '0032'): {'사장': '차관'},
}


@lru_cache(maxsize=1)
def _env_file() -> dict[str, str]:
    path = ROOT / '.env'
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding='utf-8-sig').splitlines():
        line = line.strip()
        if not line or line.startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def say(*parts: object, sep: str = ' ') -> None:
    """콘솔에 찍는다. **못 찍는 글자 하나 때문에 프로그램이 죽지 않게 한다** (#037).

    Windows 콘솔 기본 코드페이지(cp949)가 못 찍는 글자를 만나면 `UnicodeEncodeError` 를
    **예외로 올린다**. 긴 작업 중이면 거기서 통째로 멈춘다.

    **어떤 글자가 죽는지 재 봤다** (추측하면 틀린다 — #037에서 실제로 틀렸다):
      죽는다: `—`(em dash U+2014) · `–`(en dash) · `✓` · `✗` · `✅` · `❌`
      멀쩡하다: `→` `←` `↔` `■` `·` `─` `※` — cp949 확장 영역에 들어 있다
    즉 한글 문서에서 가장 흔한 **em dash 가 바로 그 글자**다.

    이 함정에 세 번 물렸다:
      #034 `scripts/daily.py` — 매일 스케줄러에서 아무 기록 없는 실패가 될 뻔했다
      #037 `kic_agent.brief` CLI — **12년 브리핑 재생성이 2021-05-18에서 조용히 끊겼다.**
           em dash 는 #034에서 내가 넣은 제목('… — 대응 내규 없음')에서 왔고, 처음에는
           이것을 **타임아웃으로 오진**했다(둘 다 같은 날짜에서 멈춘 것을 보고서야 알았다)
    그래서 `print` 를 직접 쓰지 말고 이것을 쓴다. 파일 출력은 항상 UTF-8 이라 영향이 없다.
    """
    msg = sep.join(str(p) for p in parts)
    try:
        print(msg)
    except UnicodeEncodeError:
        import sys
        enc = sys.stdout.encoding or 'utf-8'
        print(msg.encode(enc, 'replace').decode(enc, 'replace'))


def env(name: str, default: str | None = None) -> str | None:
    """`.env` 우선, 없으면 프로세스 환경 변수. 값은 로그에 쓰지 않는다."""
    return _env_file().get(name) or os.environ.get(name) or default


def require_env(name: str) -> str:
    value = env(name)
    if not value:
        raise RuntimeError(f'{name} 가 .env 에도 환경 변수에도 없습니다.')
    return value
