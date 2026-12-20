# KIC 규정 개정 영향 분석 에이전트

국부펀드 KIC AI 에이전트 공모전(데이콘·DAKER) 출품작. 2인 팀(컴퓨터학과 + 경제 전공).
일정: 예선 기획서 2026-11-12 10:00 / 본선 산출물(데모 URL, 발표 PDF, GitHub) 2026-12-22 10:00 / 본선 발표 2026-12-29.

## 먼저 읽을 것
1. `IMPLEMENTATION_PLAN.md` — 무엇을 어떤 순서로 짤지, 모듈별 명세·완료 기준·정답 사례(G1~G7). **코드는 이 문서를 따른다.**
2. `DEVLOG.md` — 지금까지의 실험 기록(#000~)과 할 일 목록(B1~B14).

## 무엇을 만드나
매일 자동으로 상위 법령·해외 소스·KIC 내규 변화를 감지해, 영향받는 KIC 내규 조문과 수정안을 찾는 에이전트.
사람은 수정안 채택과 연결 확정만 한다. 설계는 DEVLOG.md #005를 따른다.
- 연결 DB: KIC 조문 ↔ 상위 규범 조문 + 관계 유형(직접 인용·위임 / 문구 차용 / 준용·벤치마크 / 수치 연동)
- 세 갈래: A 법령 변경 → 영향 조문·수정안 / B 내규 변경 → 정합성 점검 / C 새 법령 → 관련성 판정
- 연결 찾기: ① 명시적 인용(자동 확정) ② 위임 사슬 ③ 의미 검색(용어 정규화 + BM25·임베딩 + 규범 요소 + LLM 판정, 사람 확정). 상세는 DEVLOG #007, 계획서 §4.4~4.6
- 새 법령(갈래 C): 1단계 규칙 점수(적용 대상·소관부처·인용 그래프·제개정이유) → 2단계 기관 의무 조문 역검색, 맞는 KIC 조문이 없으면 '내규 신설 필요'
- 백테스트 = 매일 파이프라인을 과거 날짜로 재생(`run_range`). 정답 사례 G1~G7은 계획서 §7, 근거는 DEVLOG #004
- LLM은 판정·수정안·애매한 분류에만 쓰고, 나머지는 규칙·검색. JSON 출력 + 디스크 캐시(계획서 §6)

## 작업 규칙
- **모든 작업은 DEVLOG.md에 새 #번호 항목으로 기록한다**: 목적 · 방법 · 코드(파일 경로) · 결과(표 위주) · 한계 · 다음 단계. 항목 목록 표와 할 일 목록(Backlog) 상태도 함께 갱신한다.
- 결과를 믿기 전에 원문 대조로 검증하고, 검증한 내용을 로그에 적는다. 처음 결과가 틀렸으면 무엇이 틀렸고 어떻게 고쳤는지도 남긴다.
- 기록과 설명은 한국어. 스크립트에는 맨 위 docstring에 목적·사용법·입출력을 적는다.
- 새 코드는 `kic_agent/` 패키지(계획서 §2), 테스트는 `tests/`(pytest). 기존 `scripts/`는 재현용으로 두고, 옮길 때는 같은 결과가 나오는지 회귀 테스트로 확인한다.
- 분석 결과물은 analysis/, 원천 자료는 data/, DB는 data/kic.db.

## 보안
- `.env`의 `MOLEG_API_KEY`(법제처 OC 값)는 화면·로그·커밋 어디에도 값을 남기지 않는다. `.env`는 .gitignore에 있다.

## 법제처 Open API (scripts/fetch_law.py)
- 신청 때 등록한 IP에서만 응답한다(이 PC). 서버에서 돌리려면 서버 IP를 법제처에 등록해야 한다.
- 버전 목록: `lawSearch.do` target=eflaw, nw=1,2,3 (연혁·시행예정·현행). 본문: `lawService.do` target=eflaw, MST, efYd, type=JSON.
- target=lsHistory(HTML)는 쓰지 않는다. 관련 법령 링크까지 잡혀 다른 법령이 섞였다(#004).
- 받은 본문의 `법령.기본정보.법령명_한글`이 대상과 같은지 반드시 확인한다. 정리는 scripts/fix_law_index.py.
- 조문마다 `<개정 YYYY.M.D>` 표시가 있어 조문 단위 변경일을 알 수 있다. 별표는 `법령.별표.별표단위`.

## KIC 내규 PDF 파싱 함정 (scripts/revision_diff.py)
- A4 가로 한 장에 두 쪽을 찍은 PDF가 있다 → `pdftotext -bbox-layout` 좌표로 왼쪽 단 → 오른쪽 단 순서로 읽는다.
- 조문 하나가 신설·삭제되면 번호가 밀린다 → 조 번호가 아니라 제목 순서로 짝을 맞춘다.
- 부칙도 `제1조(시행일)`부터 다시 시작한다 → 부칙 구간을 따로 자른다.
- 별표 표기가 `[별표1]`과 `(별표1)` 두 가지다.
- 머리말 개정 이력 조각이 본문에 끼어든다 → 노이즈 줄 제거.
- 이사회 회의록 PDF는 줄 앞에 U+F000 같은 사용자 정의 글머리 문자가 붙는다 → 제거 후 파싱.

## 자주 쓰는 명령 (KIC_agent 폴더에서)
- `python scripts/revision_diff.py data analysis` — 내규 버전 간 조문 비교
- `python scripts/board_minutes.py data/Board_minutes data analysis` — 이사회 회의록 안건 추출
- `python scripts/fetch_law.py` — 법제처 API 수집 (이 PC에서만)
- `python scripts/fix_law_index.py` — data/law 정리
- `python scripts/compare_pay.py`, `python scripts/compare_laws.py` — 상위 법령 ↔ 내규 대조
- PDF 처리에 poppler의 `pdftotext`(-bbox-layout)가 필요하다. 지금까지는 리눅스 작업 공간에서 돌렸다. **Windows에서 처음 실행하기 전에 `pdftotext -v`로 설치 여부를 확인하고, 없으면 poppler for Windows를 설치한다.**
- Windows에서는 Git for Windows를 쓰는 것이 좋다. 경로·인코딩은 UTF-8로 통일한다(`encoding='utf-8'`, CSV는 `utf-8-sig`).

## 지금 할 일
**`TODO.md` 를 먼저 본다** — 마감(12/22 10:00 제출 / 12/29 발표) 기준으로 무엇이 급한지, 누가
할 일인지, **무엇을 안 하기로 했는지**가 적혀 있다.
M0 순서(B2 → B8 → B3 → B5 → B4 → B7 → B13 → B14 → 갈래 B → 브리핑·서버)는 전부 끝났다(#034).
DEVLOG.md '할 일 목록'에서 '어디서'가 Claude Code인 항목만 한다. 기획서(B1)는 Claude 쪽에서 한다.
휴대폰에서 원격으로 이어 돌리는 방법은 `REMOTE.md`, 배포는 `web/DEPLOY.md`.
