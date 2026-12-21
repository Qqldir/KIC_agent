# KIC 규정 개정 영향 분석 에이전트

상위 법령이 개정되면 **영향받는 KIC 내규 조문을 시행일 전에 찾아내고**, 수정안 초안과 근거 원문을 함께 제시하는 에이전트입니다.

> **데모** · <https://kic-regwatch.vercel.app>
> 2015–2026년 12년치를 실제로 분석한 결과로 동작합니다.
> 읽기 전용 자료판: <https://qqldir.github.io/KIC_agent/>

국부펀드 KIC AI 에이전트 공모전(데이콘·DAKER) 출품작 · 2인 팀(컴퓨터학과 · 경제학)

---

## 풀고자 한 문제

규정 담당자는 상위 법령의 변화를 뒤늦게 확인하게 됩니다. 법령은 하루에도 수십 건이 공포되고, 그중 어떤 것이 우리 내규와 얽혀 있는지는 조문 단위로 대조해야 알 수 있습니다. 그래서 실무에서는 감사 지적을 받은 뒤에야 개정에 착수하는 일이 반복됩니다.

이 에이전트는 그 순서를 뒤집습니다. 매일 자정 법령 변경을 수집해 영향을 판정하고, **시행일 이전에** 담당자에게 조문·근거·수정안을 묶어 전달합니다. 채택 여부와 문안 확정은 사람이 판단합니다.

## 두 가지 분석 경로

| | 계기 | 산출물 |
| --- | --- | --- |
| **상위 법령 변경** | 법령이 개정·제정됨 | 영향받는 내규 조문, 수정안 초안, 대응 기한. 대응 조문이 없으면 '내규 신설 필요' |
| **내규 정합성** | KIC 내규가 개정됨 | 바뀐 문구가 상위 법령과 어긋나지 않는지 점검 |

## 분석 성능

과거 날짜 재생(백테스트)으로 측정했습니다. 정답 사례는 원문을 직접 대조해 확정했습니다.

| | |
| --- | --- |
| 양성 재현율 | **15 / 17** |
| 정밀도 | 법령 변경 **12 / 12** · 내규 정합성 **16 / 16** |
| 12년 재생 헛경보 | **0건** |
| **근거 원문 대조** | **1,010 / 1,010 (100%)** |
| 최대 조기 경보 | **3년 7개월** |
| LLM API 비용 | **0원** |
| 테스트 | **164건** |

판정에 쓰인 모든 인용문은 원문에 실제로 존재하는지 자동으로 대조합니다. 대조에 실패하면 확신도를 낮추거나 '확인 필요'로 내려 사람에게 넘깁니다.

## 설계상의 선택

**검색기는 측정해서 골랐습니다.** 12종을 비교한 결과 최고 성능 임베딩이 문자 3-gram BM25와 동률이면서 390배 느렸습니다. 임베딩을 쓰지 않은 것은 타협이 아니라 측정 결과입니다.

**그래프는 가져오되 Graph RAG는 쓰지 않습니다.** 법제처가 조문별 인용 관계를 `조항호목` 수준까지 구조화해 제공하므로 LLM 추출 단계가 불필요합니다. 요약을 거치면 근거 원문 대조가 깨진다는 점도 고려했습니다.

**판정은 규칙으로, 문장은 필요할 때만 AI로.** 로컬 LLM 판정 실험에서 근거 인용 32건이 전부 원문 대조에 실패했습니다. 규칙 판정을 기준선으로 두고, 수정안 문장 작성에만 선택적으로 AI를 사용합니다.

## 실행 방법

### 요구 사항

Python 3.12 · Node.js 20+

```bash
pip install -r requirements.txt   # pymupdf · rank-bm25 · pytest
npm install                       # 화면·API 의존성
```

핵심 경로는 위 세 패키지와 표준 라이브러리만 사용합니다. 임베딩·LLM 비교 실험용 패키지는 모두 지연 임포트라, 설치하지 않아도 파이프라인은 그대로 동작합니다.

법제처 Open API 키는 `.env`에 둡니다. 키는 신청 시 등록한 IP에서만 동작합니다.

```
MOLEG_API_KEY=발급받은_OC_값
```

### 기본 흐름

```bash
python -m kic_agent.store.build --reset --edges     # 법령·내규 적재 (최초 1회)
python scripts/watch.py                             # 수집 → 영향 분석 → 브리핑
python scripts/build_app.py                         # 분석 결과를 운영 화면으로
python -m pytest tests -q                           # 테스트 164건
```

### 과거 날짜 재생 (백테스트)

```bash
python scripts/daily.py 2024-07-02 --no-fetch       # 특정 하루
python -m kic_agent.pipeline 2015-01-01 2026-12-31  # 12년 전체
python -m kic_agent.brief 2015-01-01 2026-12-31     # 브리핑 생성
```

법제처 호출이 실패해도 파이프라인은 멈추지 않습니다. 그날 공포분만 건너뛰고, 보유한 자료로 판정과 브리핑을 이어 갑니다.

### 매일 자동 실행

`scripts/publish-watch.ps1`이 수집부터 배포까지 수행하며, Windows 작업 스케줄러가 매일 00:05에 호출합니다. 한 바퀴는 약 30초입니다.

```powershell
schtasks /Create /TN "KIC-regwatch-midnight" /SC DAILY /ST 00:05 /F `
  /TR "powershell -NoProfile -ExecutionPolicy Bypass -File <저장소>\scripts\publish-watch.ps1"
```

## 저장소 구성

```
kic_agent/            분석 엔진
  parse/                법령 JSON · 내규 PDF 파싱 (2단 편집 PDF는 글자 좌표로 복원)
  detect/               버전 간 조·항·호·별표 단위 변경 감지
  link/                 연결 탐색 — 명시적 인용 · 위임 사슬 · 의미 검색 · 규범 요소
  branches/             판정 — a_law_change(법령 개정) b_reg_change(정합성) c_new_law(제정)
  verify.py             근거 원문 대조
  brief.py              일일 브리핑 생성
  pipeline.py           하루치 실행과 과거 날짜 재생
  store/                SQLite 스키마와 적재

scripts/
  watch.py              매일 수집 → 영향 분석 → 브리핑        ← 운영 진입점
  publish-watch.ps1     수집부터 배포까지 (작업 스케줄러가 호출)
  build_app.py          분석 결과를 운영 화면 데이터로 주입
  build_site.py         브리핑을 정적 사이트로
  daily.py              하루치 수동 실행
  (그 외)               수집 · 평가 · 분석 재현 스크립트

web/                  운영 화면 (단일 HTML, 외부 요청 없음)
api/                  결정 저장 · AI 초안 API (서버리스 함수)
tests/                pytest 164건 + 화면 로직 검증
data/                 법령 JSON · 내규 PDF · 이사회 회의록
analysis/             분석 산출물 · 일일 브리핑 · 개발 보고서
site/                 배포되는 화면과 브리핑
```

## 사용 기술

| 영역 | 기술 |
| --- | --- |
| 분석 엔진 | Python 3.12 · SQLite · rank_bm25 · PyMuPDF |
| 데이터 | 법제처 Open API (`lawSearch` `lawService` `lsDelegated`) · ALIO 공시자료 |
| 화면 | 단일 HTML + 인라인 SVG (빌드 도구·외부 요청 없음) |
| 서버 | Vercel Functions (Node) · Neon Postgres |
| 검증 | pytest 164건 · 화면 로직 검증 · 근거 원문 대조 |

## 데이터 규모

법령 37개 · 버전 1,090개 · 조문 단위 1,029,879개 · 위임·인용 간선 24,261개
KIC 내규 8개 규정 · 54개 버전 · 이사회 회의록 30회분
연결 DB 167건 · 누적 판정 565건 · 일일 브리핑 297건

## 문서

| | |
| --- | --- |
| [analysis/project_report.md](analysis/project_report.md) | 개발 보고서 — 설계 배경, 선택의 근거, 기술 상세 |
| [DEVLOG.md](DEVLOG.md) | 작업 기록 — 실험과 측정 과정 |
| [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md) | 모듈 명세와 완료 기준 |
| [web/DEPLOY.md](web/DEPLOY.md) · [web/DEPLOY_SERVER.md](web/DEPLOY_SERVER.md) | 배포와 운영 |
| [web/README.md](web/README.md) | 화면 설계 — 권한 · 코멘트 · 메일 시나리오 |

## 자료 출처

- **법령** — 법제처 국가법령정보 공동활용 Open API
- **KIC 내부규정 · 이사회 회의록** — 공공기관 경영정보 공개시스템(ALIO), 수집일 2026-11-04~05

모두 공개된 창구에서 수집했으며, 분석 결과와 인용은 원문 출처를 함께 기록합니다.
