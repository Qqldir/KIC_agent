# 구현 계획서 — KIC 규정 개정 영향 분석 에이전트

Claude Code가 이 문서를 보고 코드를 작성한다. 설계 배경과 실험 기록은 `DEVLOG.md`(#000~#008), 작업 규칙은 `CLAUDE.md`.
상태 표시: ✅ 있음(검증됨) / 🟡 일부 있음 / ⬜ 없음.

---

## 0. 목표와 범위

**한 줄 정의**: 매일 자동으로 상위 법령·해외 소스·KIC 내규의 변화를 감지해, 영향받는 KIC 내규 조문을 찾고 '수정 필요 / 영향 없음 / 확인 필요'로 판정해 수정안과 근거를 일일 브리핑으로 낸다. 사람은 수정안 채택과 연결 확정만 한다.

| 마일스톤 | 기한 | 반드시 될 것 |
| --- | --- | --- |
| M0 예선 근거 | 2026-11-11 | B2 API 시험, B3 명시적 인용 DB 1차본, B4 재생 최소판(복무규정 2024-07-02 감지) — 기획서 '실현 가능성'에 쓸 결과 |
| M1 본선 1주차 | 2026-12-09 | 저장소 구조·SQLite DB·파서 이관, 갈래 A 전체, 재생 모드 |
| M2 본선 2주차 | 2026-12-16 | 의미 검색(B13), 갈래 C 1단계(B14), 갈래 B 최소판, 검증기 |
| M3 본선 3주차 | 2026-12-22 10:00 | 일일 브리핑 화면(데모 URL), 백테스트 결과표, 시연 영상, GitHub 정리 |

MVP 바깥(발표에서 확장 로드맵으로만): 책무구조도·내부통제 점검항목, 계약서, 상품·고객 문서, 감독 보고 서식, 전산 로직.

---

## 1. 전체 흐름 (매일 1회)

```
[1 수집] 연결된 법령 버전목록(시행예정 포함) · 새 제정/개정 법령 목록 · 해외 제재/감독 발표 · KIC 내규(ALIO)
   ↓
[2 변경 감지·분류] change_events 생성 → 세 갈래로
   ├─ A 법령이 바뀜   → 연결 DB 조회 → 신구 비교 → 수정 필요 / 영향 없음 → 수정안·대응 기한
   ├─ B 내규가 바뀜   → 연결 법령과 정합성 점검 → 위반 소지 / 기준 차이 / 문제없음
   └─ C 새 법령이 생김 → 1단계 규칙 점수 → 2단계 조문 매칭 → 연결 후보 / 내규 신설 필요
   ↓
[3 원문 대조 검증] 근거 인용이 원문에 실제로 있는가, 확신도 → 낮으면 재검색 1회 → 그래도 낮으면 '확인 필요'
   ↓
[4 일일 브리핑] 영향 보고서 · 영향 없음(근거) · 확인 필요  → [5 사람 결정] → 확정 결과를 연결 DB에 반영
```

**재생(replay) 모드**: `run_day(date, replay=True)`는 그 날짜까지 공포된 자료만 보이게 하고 같은 파이프라인을 돈다. 백테스트 = 과거 날짜 구간을 하루씩 재생.

---

## 2. 목표 폴더 구조

기존 `scripts/`는 그대로 두고(재현용), 새 코드는 패키지로 만든다. 기존 함수는 옮겨 오면서 테스트로 같은 결과를 확인한다.

```
KIC_agent/
├── kic_agent/
│   ├── config.py            경로, .env 로드(MOLEG_API_KEY, LLM 키), 상수
│   ├── sources/
│   │   ├── law_api.py       법제처 클라이언트 (scripts/fetch_law.py에서 이관)
│   │   ├── alio.py          KIC 내규 PDF 수집 — 우선 data/<규정>/ 폴더 감시로 대체
│   │   └── overseas.py      해외 제재·감독 소스 (B10 결정 후)
│   ├── parse/
│   │   ├── regulation_pdf.py  내규 PDF → 조문 (scripts/revision_diff.py의 pdf_lines, parse 이관)
│   │   └── law_json.py        법제처 JSON → 조·항·호 단위, 별표, <개정> 표시
│   ├── store/db.py          SQLite 스키마·입출력 (data/kic.db)
│   ├── link/
│   │   ├── explicit.py      명시적 인용 추출 (B3)
│   │   ├── normalize.py     용어 정규화 사전
│   │   ├── norms.py         규범 요소 추출 (대상·기간·한도·주체·의무/금지)
│   │   └── semantic.py      하이브리드 검색 + LLM 판정 (B13)
│   ├── detect/changes.py    버전 비교 → change_events
│   ├── branches/
│   │   ├── a_law_change.py
│   │   ├── b_reg_change.py
│   │   └── c_new_law.py     (B14)
│   ├── llm.py               LLM 호출 래퍼 (JSON 출력, 디스크 캐시)
│   ├── verify.py            근거 인용 원문 대조
│   ├── brief.py             일일 브리핑 (Markdown + HTML)
│   └── pipeline.py          run_day(date, replay) / run_range(start, end)
├── tests/                   pytest. 정답 사례(§7)는 테스트로 고정
├── scripts/                 기존 분석 스크립트 (#001~#004)
├── data/                    원천 자료 (law/, Board_minutes/, <규정 폴더>/), kic.db
└── analysis/                분석 결과물, 브리핑 출력(analysis/briefings/YYYY-MM-DD.md)
```

환경: Python 3.12.4. 의존성은 최소로(`requirements.txt`): 표준 라이브러리 + `pymupdf`(PDF) + `rank_bm25`(키워드 검색) + `pytest`. **임베딩은 쓰지 않기로 했다(§4.6-3, 2026-11-06)**. LLM은 판정·수정안에만 쓰고 공급자는 아직 미정(§6).

PDF: **poppler가 아니라 pymupdf 글자 좌표를 쓴다**(#010). 이 PC의 `pdftotext`는 Git for Windows에 딸린 Xpdf 4.00이라 `-bbox-layout`이 없다. poppler 백엔드(`backend='poppler'`)는 #001~#004 재현용으로 남겨 뒀다.

---

## 3. 데이터 모델 (SQLite, `kic_agent/store/db.py`)

핵심 원칙: **조문의 정체성은 버전과 분리**한다. 법령은 `법령ID + 조문번호 + 조문가지번호 + 항번호`(MST는 버전마다 바뀌므로 정체성으로 쓰지 않는다), 내규는 `규정 + 조문 키`. 버전별 문구는 별도 테이블.

| 테이블 | 주요 컬럼 | 비고 |
| --- | --- | --- |
| `regulations` | reg_id, name, folder, dept | dept = 소관부서(#003, 업무분장세칙에서 보강) |
| `reg_versions` | reg_id, version_date, revised_on, rev_no, file | revised_on = PDF 머리말 마지막 개정일 |
| `reg_units` | reg_id, version_date, article_key, title, hang, text | 항 단위. 별표는 article_key='별표1' 등 |
| `laws` | law_id(법령ID), name, short_name(법령명약칭), ministry, kind(법률/대통령령…) | |
| `law_versions` | law_id, mst, effective, promulgated, change_kind, reason_text | reason_text = 제개정이유 |
| `law_units` | law_id, mst, jo, jo_branch, hang, text, amend_tags, jo_key, moved_from, moved_to, changed_flag | 법제처 `조문키`, `조문이동이전/이후`, `조문변경여부`, `<개정 …>` 표시 그대로 저장 |
| `links` | link_id, reg_id, article_key, hang, law_id, jo, jo_branch, hang_law, relation_type, method, status, evidence_reg, evidence_law, confidence, created_at, confirmed_by | relation_type ∈ {direct_ref, wording, benchmark, numeric}; method ∈ {explicit, delegation, semantic, manual}; status ∈ {auto_confirmed, candidate, confirmed, rejected} |
| `change_events` | event_id, detected_on, source(law/reg/new_law/overseas), object_id, version_key, promulgated, effective, diff_json | |
| `findings` | finding_id, event_id, reg_id, article_key, verdict, relation_type, rationale, evidence_json, draft_text, due_date, confidence, branch(A/B/C) | verdict ∈ {needs_change, no_impact, needs_review, new_article_needed, standard_gap} |
| `decisions` | finding_id, decided_on, decision(accept/reject/edit), note | 사람 결정 → links/status 갱신 |

---

## 4. 모듈별 명세와 완료 기준

### 4.1 `sources/law_api.py` — 법제처 클라이언트 (🟡 scripts/fetch_law.py v3, B2 시험 완료 #009)

**동작 확인된 호출 형식** (모두 `OC=<MOLEG_API_KEY>`, `type=JSON`. 등록 IP(사용자 PC)에서만 응답)

| 용도 | 호출 | 비고 |
| --- | --- | --- |
| 버전 목록 | `lawSearch.do target=eflaw query=<법령명> nw=1,2,3 display=100` | 법령명 정확 일치만 취한다 |
| 본문 | `lawService.do target=eflaw MST=<MST> efYd=<시행일>` | **`법령.기본정보.법령명_한글`이 다르면 버린다** |
| **그날 공포 전체** | `lawSearch.do target=eflaw nw=1,2,3 ancYd=<YYYYMMDD>~<YYYYMMDD> display=100 page=N` | 매일 수집·갈래 C의 입구 |
| 위임·하위 법령 | `lawService.do target=lsDelegated MST=|ID=` | `위임조문정보[].위임정보.위임구분` ∈ {인용법령, 시행령, 위임규정} |
| 법령체계도 | `lawService.do target=lsStmd MST=` | `상하위법` |
| 신구법 대비 | `lawService.do target=oldAndNew MST=` | `구조문목록`/`신조문목록` |

- **`ancYd`는 범위 형식만 먹는다.** 하루만 받을 때도 `20240702~20240702`로 쓴다. 단일 값(`ancYd=20240702`)은 필터가 무시돼 전체 5,631건이 온다.
- **과거 날짜에 `target=law`(현행법령)를 쓰면 안 된다.** 2024-07-02 공포분이 `law` 13건 vs `eflaw nw=1,2,3` 146건 — 그 뒤 다시 개정된 법령이 현행 목록에서는 과거 공포일로 조회되지 않는다. 재생 모드는 반드시 `eflaw nw=1,2,3`.
- `display` 최대 100 → `page`를 넘겨 전부 받는다. 같은 `법령ID`가 시행일자만 달라 여러 번 올 수 있다 → `법령ID + 시행일자`로 중복 제거.
- 목록 응답에 `법령ID, MST, 법령명한글, 법령약칭명, 법령구분명, 소관부처명/코드, 공포일자/번호, 시행일자, 제개정구분명`이 모두 있다 → 갈래 C 1단계의 소관부처·타법개정 점수는 **본문을 받기 전에** 계산한다.
- `lsDelegated`가 조문별 인용을 `조항호목`까지 구조화해 준다 → **법령↔법령 인용은 정규식으로 뽑지 않는다.** B3의 정규식은 법제처에 없는 KIC 내규 PDF 쪽에만 쓴다. 위임 사슬(§4.4 경로 ②)은 이 호출로 만든다.
- 쓰지 않는 것: `target=lsHistory`(HTML) — 다른 법령이 섞였다(#004). `target=lsNewOld` — HTTP 404. `target=thdCmp`(3단비교) — 빈 응답, 보류.
- 아직 시험 안 함: `target=admrul`(행정규칙 — 기재부 공공기관 인건비 지침이 여기 있을 가능성, B11).
- 서버로 옮길 때 서버 IP를 법제처에 등록해야 한다(B12).

### 4.2 `parse/regulation_pdf.py` (✅ scripts/revision_diff.py v2.4에서 이관)
- 좌표 기반 읽기 순서(2-up 가로 쪽은 왼쪽 단 → 오른쪽 단), 노이즈 줄 제거, 본문/부칙/별표 분리, `[별표]`·`(별표)` 둘 다, 부칙 번호 재시작 처리.
- 추가할 것: 항(①②…) 단위 분리, 별표 표를 셀 단위로(B7).
- 완료 기준: 기존 analysis/revision_detail.json과 같은 조문 변경 목록을 다시 만든다(회귀 테스트).

### 4.3 `parse/law_json.py` (🟡 scripts/compare_laws.py의 unit_text)
- 조문단위 → 조·항·호·목 텍스트, `<개정 YYYY.M.D>`·`<신설 …>` 표시 추출, 별표(별표단위) 텍스트.
- `조문여부 == '전문'`(장·절 제목)은 건너뛴다.

### 4.4 `link/explicit.py` — 명시적 인용 추출 (B3, ⬜) — M0
패턴(정규식) 우선, 애매한 것만 후보로:
1. `「법령명」` (+ 뒤따르는 `제N조(의M)? 제M항 제K호`)
2. 정의 조항 해석: `「X」(이하 "법"이라 한다)`, `같은 법 시행령(이하 "영"이라 한다)` → 문서 안 별칭 사전
3. 약칭: `공사법` → 한국투자공사법 (법제처 `법령명약칭` + 수동 사전)
4. `법 제2조제6호`, `영 제31조`, `시행령 제64조 제2항` 같은 짧은 참조 → 별칭 사전으로 풀기
5. 내규 간 참조: `직제규정 제3조 제4항`(업무분장세칙 제1조) → 내규↔내규 링크(relation_type=direct_ref)
- 출력: links(method=explicit, status=auto_confirmed), evidence_reg = 인용 문장.
- **완료 기준 (원문에서 확인된 인용)**:

| KIC 조문 | 기대 연결 |
| --- | --- |
| 내부통제기준 제1조 | 한국투자공사법 제26조, 같은 법 시행령 제10조 |
| 내부통제기준 제20조 | 자본시장과 금융투자업에 관한 법률 시행령 제64조 제2항 |
| 이해충돌 운영세칙 제1조 | 공직자의 이해충돌 방지법(법), 같은 법 시행령(영) |
| 이해충돌 운영세칙 제2조 | 법 제25조, 영 제31조 |
| 이해충돌 운영세칙 제3조 (2025판) | 법 제2조제6호 |
| 이해충돌 운영세칙 제14조 (2025판) | 법 제21조 |
| 이해충돌 운영세칙 제15조 (2025판) | 법 제22조제1항 |
| 업무분장세칙 제1조 | 직제규정 제3조 제4항 (내규↔내규) |
| 임원보수규정 제3조 | 「보수규정」(KIC 내규) 준용 |

### 4.5 `link/normalize.py`, `link/norms.py` (⬜)
- 용어 사전(양방향): 사장 ↔ 소속기관장·행정기관의 장·기관장 / 임직원·직원 ↔ 공직자·공무원 / 공사 ↔ 공공기관 / 여직원 ↔ 여성공무원. 검색 전 양쪽에 적용.
- 규범 요소(정규식): 연령(`만? \d+세 이하`, `초등학교 \d학년 이하`), 기간(`\d+개월`, `\d+일`, `\d+주`), 시간(`1일 최대 \d+시간`), 금액(`[\d,]+천원`), 비율(`\d+%`, `100분의 \d+`), 주체(`…은/는` 앞 명사), 양태(하여야 한다 / 할 수 있다 / 아니 된다).
- 완료 기준: 휴가세칙 제18조(2024-12판)와 복무규정 제20조⑤(2024-07-02)에서 {8세 이하, 초등학교 2학년 이하, 36개월, 1일 최대 2시간}이 양쪽 모두 추출되고 일치.

### 4.6 `link/semantic.py` — 의미 검색 (B13, ⬜) — M2
1. 단위: 양쪽 항 단위, 앞에 `[규정명] 제N조(제목)` 문맥 붙이기.
2. 후보 좁히기: KIC 규정 → 분야(인사·노무 / 청렴 / 보안 / 자산운용 / 지배구조) → 분야별 법령 풀(설정 파일 `config/law_pool.yaml`). 시작 풀: 인사·노무 = 국가공무원 복무규정, 공무원보수규정, 근로기준법, 남녀고용평등법 / 청렴 = 공직자의 이해충돌 방지법(+시행령), 청탁금지법 / 보안 = 보안업무규정 / 자산운용 = 자본시장법(+시행령), 한국투자공사법(+시행령) / 지배구조 = 한국투자공사법, 공공기관운영법.
3. **검색기 결정: BM25(문자 3-gram) + 용어 정규화. 측정해서 골랐다(#015).**
   - 검색기 10종을 같은 정답 집합(질의 8개, 후보 2,216단위)에 돌린 결과, **어휘 기반 6종이
     전부 recall@1 = 1.0**으로 동률이었다. 그중 의존성이 없고 가장 빠른 것을 골랐다
     (문자 3-gram 적합 0.4초 vs Kiwi 형태소 6.0초).
   - 후보 풀을 745 → 2,216단위로 **키웠더니 성능이 올라갔다**(IDF 효과). → **분야별 좁히기는
     정확도가 아니라 속도·LLM 비용 때문에 한다.**
   - 공백 토큰만 실패했다(recall@1 0.625) — 한국어 조사 때문. 문자 n-gram이나 형태소가 필요하다.
   - 용어 정규화는 검색 지표를 바꾸지 않았다. 값어치는 **판정 단계(§4.8)**에 있다(#013에서 G5 해결).
   - 임베딩은 어휘 검색을 넘지 못했다(#015 표). `link/semantic.py`는 교체 가능하게 짜 뒀다.
4. 규범 요소 일치 점수를 더해 재정렬. **단독으로는 못 쓴다**(recall@1 0.25 — 보안세칙처럼 숫자가
   없는 조문이 많다). RRF에 무조건 섞으면 오히려 나빠진다(1.0 → 0.375). **점수가 0이 아닐 때만**
   가산한다. 쓸모는 '찾기'가 아니라 '찾은 뒤 어느 항인지 고르기'다(항 recall@5 0.667).
5. 상위 5개를 LLM에 보내 판정(§6 스키마): relation_type, 양쪽 근거 문장, confidence.
6. verify.py로 근거 문장 원문 대조 → 통과한 것만 links(method=semantic, status=candidate).
- **완료 기준**: §7 정답 연결 중 의미 검색 대상(G1~G3, G7)의 recall@5 ≥ 0.75, recall@20 = 1.0. 결과를 DEVLOG에 표로.
- 참고: 문자 3-gram 겹침은 문구 차용에는 강하고(84%, 77%) 준용 관계에는 약했다(25%→40%) — #004. 그래서 정규화 + 규범 요소가 필요하다.

### 4.7 `detect/changes.py` (🟡 버전 비교 로직은 scripts에 있음)
- 법령: 오늘 목록(시행예정 포함) vs DB → 새 MST. 새 버전을 직전 버전과 항 단위 비교(`조문변경여부`, `<개정>` 표시, 텍스트 diff 셋 다 사용). `조문이동이전/이후`로 번호 이동 추적.
- 내규: data/<규정>/에 새 PDF가 생기면 직전 버전과 비교(regulation_pdf).
- 공포일 기준으로 감지한다(시행 전 알림). due_date = 시행일.

### 4.8 `branches/a_law_change.py` — 갈래 A (⬜) — M0 최소판, M1 완성
바뀐 법령 단위마다:
1. links에서 연결된 KIC 단위 조회(+ 연결 없는 경우 semantic 보조 검색, status=candidate).
2. 변경 성격 분류: **자구 정비만**(자→사람, 의한→따른, 띄어쓰기·문장부호, 목 번호만 이동) → no_impact. 정비 사전 + 규범 요소가 그대로인지로 판단, 애매하면 LLM.
3. 참조형 연결(direct_ref)은 **참조한 호·항의 텍스트가 바뀌었는지**만 본다. 다른 호만 바뀌었으면 no_impact.
4. 그 외: relation_type별 처리 → needs_change + 수정안 초안(LLM, 신구 대조표 형식) + due_date.
- **완료 기준**: G1·G2·G7은 needs_change, G5·G6은 no_impact (§7).

### 4.9 `branches/b_reg_change.py` — 갈래 B (⬜) — M2 최소판
- 바뀐 KIC 단위 → 연결 법령의 그 시점 버전과 비교 → verdict: direct_ref·wording이면 '위반 소지'(needs_change), benchmark면 standard_gap, numeric이면 계산 검증.
- **완료 기준**: G3(보안세칙 2021-03판 옛 용어)와 G4(이해충돌 세칙 2022판, 법 제21·22조 조치 규정 없음)를 지적. **변형 시험**: 정답 조문 수치를 바꾼 가짜(36개월→24개월, 8세→5세)를 잡아낸다.

### 4.10 `branches/c_new_law.py` — 갈래 C (B14, ⬜) — M2
- 1단계 규칙 점수(가중치는 설정 파일): 정의·적용범위 조항(대개 제2·3조)에 '공공기관'·'공직자'·「공공기관의 운영에 관한 법률」·'금융회사'·'한국투자공사' / 소관부처 목록(재정경제부, 금융위원회, 인사혁신처, 국민권익위원회, 고용노동부, 국가정보원) / 연결 DB 법령이나 KIC 근거법을 인용·타법개정 / 제개정이유와 KIC 규정 요약의 의미 유사도.
- 2단계: 기관 의무 조문 추출('…기관의 장은', '소속기관장은' + '하여야 한다') → KIC 조문 역검색 → 맞으면 links 후보 + 갈래 A, **기관 의무인데 맞는 KIC 조문이 없으면 new_article_needed**.
- **완료 기준**: 이해충돌방지법 공포일 재생에서 1단계 통과, 2단계가 법 제21·22조를 new_article_needed로. 같은 날 공포된 무관한 법령은 1단계에서 탈락.

### 4.11 `verify.py` (⬜)
- 근거 인용은 공백 정규화 후 원문 부분 문자열이어야 한다. 아니면 근거에서 빼고 confidence를 낮춘다. 근거가 하나도 안 남으면 needs_review.
- 확신도 기준 미달 → 검색 범위 넓혀 1회 재시도 → 그래도 미달이면 needs_review.

### 4.12 `brief.py` (⬜) — M3
- analysis/briefings/YYYY-MM-DD.md(+ .html): 감지된 변화 수 / 영향 보고서(조문, 판정, 근거 원문 인용, 신구 대조, 수정안, 기한, 담당 부서) / 영향 없음(근거 한 줄) / 확인 필요.

### 4.13 `pipeline.py` (⬜) — M0 최소판
- `run_day(date, replay=False)`: 수집 → 감지 → 갈래 → 검증 → 브리핑. replay면 `promulgated <= date`인 버전만 보이게 한다(data/law/index.csv의 promulgated 사용).
- `run_range(start, end)`: 하루씩 재생, 날짜별 브리핑과 요약 CSV.
- **M0 완료 기준(B4)**: `run_range(2024-06-25, 2024-07-10)`에서 국가공무원 복무규정 개정(2024-07-02) 감지 → 휴가세칙 제18조 needs_change. LLM 없이 규칙(연결 + 규범 요소 비교)만으로 되게 한다.

---

## 5. 기존 자산 (그대로 쓰거나 이관)

| 파일 | 상태 | 쓸 곳 |
| --- | --- | --- |
| scripts/revision_diff.py v2.4 | ✅ | parse/regulation_pdf.py, detect(내규) |
| scripts/board_minutes.py | ✅ | 의결일 검증, 소관부서 |
| scripts/fetch_law.py v2 | ✅ (사용자 PC에서만) | sources/law_api.py |
| scripts/fix_law_index.py | ✅ | 법령 파일 정리 |
| scripts/compare_pay.py | ✅ | numeric 관계(G7) 검증 로직 |
| scripts/compare_laws.py | ✅ | 법령 단위 타임라인, KIC 개정일 추출(kic_exact_dates) |
| data/law/ 99개 버전 + index.csv | ✅ | 법령 DB 초기 적재 |
| analysis/revision_detail.json | ✅ | 내규 변경 정답 재료 |

---

## 6. LLM 사용 원칙 (`kic_agent/llm.py` ✅)
- 쓰는 곳만: 의미 검색 판정(§4.6-5), 자구 정비 애매한 경우(§4.8-2), 수정안 초안(§4.8-4), 갈래 B 판정, 갈래 C 의무 조문 추출 보조. 나머지는 규칙·검색.
- **LLM이 필요한 이유가 측정으로 확인됐다(#015)**: 규칙 판정기는 **어려운 오답 거부 1.0인데 실제 관계 탐지가 0.625**다(8건 중 3건을 'none'으로 버린다). 검색은 정답 8건을 모두 1위로 올리므로 **병목은 검색이 아니라 판정이다.**
- 공급자는 설정으로 교체(`anthropic` / `openai` / `google` / `local`). 키는 `.env`, 저장소에 넣지 않는다. temperature 0.
- `local` 공급자는 transformers 로 이 PC에서 돌린다(키·비용 없음). 단 이 PC는 CPU 전용 + RAM 8GB라 1.5B급까지만 현실적이고, **판정 1건에 수백 초**가 걸린다 — 디스크 캐시가 필수다.
- 응답은 디스크 캐시(analysis/llm_cache/, 입력 해시 키) — 재생·백테스트 재현성과 비용 때문.
- 출력은 JSON 스키마 강제. 판정 스키마:
```json
{"relation_type": "direct_ref|wording|benchmark|numeric|none",
 "verdict": "needs_change|no_impact|needs_review|new_article_needed|standard_gap",
 "evidence_reg": ["KIC 원문 그대로 인용"], "evidence_law": ["법령 원문 그대로 인용"],
 "rationale": "한두 문장", "confidence": 0.0}
```

---

## 7. 정답 사례 (B5: analysis/backtest_seed.csv로 만들고 tests/에 고정)

| id | KIC 조문 | 상위 규범 | 관계 유형 | 법령 변경(공포/시행) | KIC 반영일 | 기대 판정 |
| --- | --- | --- | --- | --- | --- | --- |
| G1 | 휴가세칙 제18조(육아시간) | 국가공무원 복무규정 제20조⑤ | benchmark | 2024-07-02 시행 | 2024-12-18 | A: needs_change |
| G2 | 휴가세칙 제17조(모성보호) | 국가공무원 복무규정 제20조④ | benchmark | 2025-07-22 시행 | 2025-09-22 | A: needs_change (유력, 사람 확정 필요) |
| G3 | 보안세칙 제14~19조(비밀·암호자재취급인가) | 보안업무규정 제8·9조 등 | wording | 2020-01-14 개정(2020-02-15 시행), 2021-01-01 시행분 | 2023-03-17 | A: needs_change(그 당시) / B: 2021-03판에 용어 불일치 지적 |
| G4 | 이해충돌 운영세칙 제14·15조 | 공직자의 이해충돌 방지법 제21·22조 | wording | 2022-05-19 제정 시행 | 2025-01-07 신설 | C: new_article_needed / B: 2022판에 누락 지적 |
| G5 | 내부통제기준 제1조 | 한국투자공사법 제26조 | direct_ref | 2020-06-09 개정 (자구 정비) | 변경 없음 | A: no_impact |
| G6 | 이해충돌 운영세칙 제3조 | 공직자의 이해충돌 방지법 제2조제6호 | direct_ref | 2026-03-24 개정, 2026-10-02 시행 (제3호 목록만 변경) | 변경 없음 | A: no_impact |
| G7 | 임원보수규정 별표1 | 공무원보수규정 별표 32 | numeric | 매년 1월 초 시행 (2016~2026) | 매년 49~81일 뒤 | A: needs_change ×11 |

backtest_seed.csv 컬럼: `id, reg_folder, article_key, law_name, law_unit, relation_type, law_change_promulgated, law_change_effective, kic_revised_on, expected_branch, expected_verdict, label_status(draft/confirmed), labeled_by, note`. 경제 팀원이 label_status를 confirmed로 바꾼다.

평가 지표: 갈래 A 재현율(needs_change를 놓치지 않나), 헛경보(G5·G6에서 no_impact), 지연 사례(G3·G4)에서 '몇 일 일찍 알렸나', 의미 검색 recall@k.

---

## 8. 작업 순서 (Backlog와 같은 번호)

1. **B2** `fetch_law.py` 시험 항목 추가 후 실행 → §4.1 갱신.
2. **B8** git 초기화, .gitignore 확인(.env 제외), GitHub 비공개 저장소.
3. **B3** `link/explicit.py` + `parse/law_json.py` + `store/db.py` 최소판 → §4.4 표 통과.
4. **B5** backtest_seed.csv + tests/test_gold.py (지금은 일부 xfail).
5. **B4** `pipeline.run_range` 최소판 + `branches/a_law_change.py` 규칙판 → G1 재생 통과. ← 여기까지 M0.
6. B7 별표 셀 파싱 → G7 자동화.
7. B13 의미 검색 → recall@k 보고.
8. B14 갈래 C 1단계 → G4 재생.
9. 갈래 B 최소판 + 변형 시험.
10. brief.py + 데모 화면, B12 서버·IP 등록·매일 실행.

각 단계가 끝나면 DEVLOG.md에 새 #항목(목적·방법·코드·결과·한계·다음 단계)과 Backlog 상태를 갱신한다.
