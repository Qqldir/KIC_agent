# 화면과 open-saas 연결 설계

| 파일 | 무엇 |
| --- | --- |
| `mockup.html` | **단일 HTML 목업.** 팀 검토용. 파일을 그대로 열면 된다(외부 요청 0건) |
| `README.md` | 이 문서 — 목업 ↔ [open-saas](https://github.com/wasp-lang/open-saas) 매핑 설계 |

## 1. 목업이 담은 것 (워크플로 5화면)

| # | 화면 | 보이는 것 | flow |
| --- | --- | --- | --- |
| 1 | **대시보드** | 오늘 감지 수·판정 분포, 처리해야 할 것, 기한 임박, 백테스트 성능 | — |
| 2 | **일일 브리핑** | 변화가 있던 날 245일의 목록, flow 구분, 날짜별 요약 | 1·2 |
| 3 | **영향 보고서 상세** | 신구 대조, 어긋난 규범 요소, 수정안 초안·편집, **전문가 코멘트 스레드**, 처리 버튼, **메일 미리보기** | 1 |
| 4 | **내규 정합성** | 규정별 점검 결과, 용어 불일치 근거, 변형 시험 | 2 |
| 5 | **연결 DB** | 전체 167건, 확정 대기 후보와 확정/반려, 경로별 구성 | — |

**데이터는 실측값이다.** 12년 재생(2015~2026)의 브리핑 245건·수정 필요 12건·연결 167건,
G1(2024-07-02 휴가세칙 제18조)·G7(2024-01-05 임원보수규정 별표1)의 신구 문구와 수정안 초안은
`analysis/briefings/` 에서 그대로 가져왔다. 자세한 근거는 `DEVLOG.md`.

**역할은 2단계다.** 오른쪽 위에서 바꿔 보면 권한 차이가 바로 보인다.

| 역할 | 할 수 있는 것 |
| --- | --- |
| **준법감시 담당자** | 전문가 배정, 수정안 편집·채택·반송, 소관부서 발송, 연결 확정 |
| **소관부서 전문가** | 담당 규정 수정안에 **검토 의견·동의·보류**만 |

---

## 2. 메일 시나리오 (알림 + 매직링크 승인)

실무에서 소관부서 전문가는 이 시스템에 **매일 들어오지 않는다.** 그래서 **메일이 입구**가 되어야
한다. open-saas에 이메일 인증(`auth.methods.email`)과 발송(`emailSender`)이 이미 들어 있어
그대로 쓴다.

| # | 언제 | 받는 사람 | 내용 | 링크 |
| --- | --- | --- | --- | --- |
| M1 | 매일 아침 (브리핑 생성 후) | 담당자 · 구독한 전문가 | 그날 감지 수, 수정 필요 목록, 기한 임박 | 브리핑 화면 |
| M2 | 담당자가 '검토 요청' | 해당 소관부서 전문가 | 어느 조문이 왜 어긋났는지 + 바뀐 기준 요약 | **매직링크 → 영향 보고서 상세** |
| M3 | 전문가가 의견·동의·보류 등록 | 담당자 | 누가 무슨 의견을 남겼는지 | 해당 코멘트 |
| M4 | 담당자가 '수정안 채택' | 전문가 · 소관부서장 | 확정된 수정안 + 신구 대조표 | 보고서 |
| M5 | 기한 D-7 / D-1 / 초과 | 담당자 (초과 시 + 부서장) | 미처리 목록 | 대시보드 |

**매직링크 (M2가 핵심)**
- 담당자가 '검토 요청'을 누르면 `ReviewInvite`(토큰, 만료 24시간, 대상 보고서, 수신자)를 만들고
  메일에 `/r/<token>` 링크를 넣는다.
- 전문가가 링크를 누르면 **비밀번호 없이** 해당 보고서 화면으로 들어온다. 토큰은 **그 보고서에만**
  유효하다 — 다른 보고서는 못 본다.
- 만료·사용 후에는 일반 로그인(이메일 링크)으로 넘긴다.

**왜 비밀번호를 안 쓰나** 소관부서 전문가는 1년에 몇 번 쓰는 사용자다. 계정을 만들어 두면
비밀번호를 잊고 전화가 온다. 이메일 소유만 확인하면 충분하다 — 조직 메일(`@kic.kr`) 도메인
제한으로 1차 차단하고, 토큰 범위로 2차 차단한다.

**보내지 않는 것** 내규 원문 전체와 법령 전문은 메일에 넣지 않는다. 메일에는 **요약과 링크만**
넣고 본문은 화면에서 본다. 메일 유출 위험을 줄이고, 개정 중인 문안이 메일함에 남지 않게 한다.

---

## 3. open-saas 매핑

### 3.1 엔티티 (Prisma)

지금 SQLite 스키마(`kic_agent/store/db.py`, 11개 표)를 그대로 쓰고, **사람 쪽 표만 더한다.**

| 새 엔티티 | 컬럼 | 왜 |
| --- | --- | --- |
| `User` | id, email, role(`officer`\|`expert`), name, dept, isActive | open-saas 기본 User에 role·dept 추가 |
| `RegOwner` | regId, userId | 어느 전문가가 어느 규정을 담당하나 (#003의 소관부서 라우팅) |
| `ReviewTask` | id, findingId, assigneeId, state(`assigned`\|`reviewing`\|`agreed`\|`held`\|`accepted`\|`rejected`), dueDate | 보고서 하나의 처리 상태 |
| `Comment` | id, findingId, userId, body, kind(`opinion`\|`agree`\|`hold`), createdAt | **전문가 코멘트 스레드** |
| `ReviewInvite` | token, findingId, email, expiresAt, usedAt | 매직링크 |
| `MailLog` | id, kind(M1~M5), to, subject, findingId, sentAt, error | 보냈는지 확인 |

**기존 표는 손대지 않는다.** `findings`·`links`·`decisions`는 파이프라인이 쓰는 그대로 두고,
웹은 읽고 `decisions`·`ReviewTask`에만 쓴다. 파이프라인(Python)과 웹(Node)이 같은 DB를 보되
**쓰는 표가 겹치지 않게** 나눈다.

### 3.2 라우트 · 페이지

| 경로 | 화면 | 접근 |
| --- | --- | --- |
| `/` | 대시보드 | 로그인 |
| `/briefings` · `/briefings/:date` | 일일 브리핑 | 로그인 |
| `/findings/:id` | 영향 보고서 상세 | 로그인 또는 유효한 매직링크 |
| `/consistency` | 내규 정합성 | 로그인 |
| `/links` | 연결 DB | **담당자만** |
| `/r/:token` | 매직링크 수신 → `/findings/:id`로 | 토큰 |
| `/settings/alerts` | 알림 설정 | 로그인 |

### 3.3 Operations (query / action)

| 종류 | 이름 | 권한 |
| --- | --- | --- |
| query | `getDashboard`, `getBriefings`, `getFinding`, `getConsistency` | 로그인 |
| query | `getLinkCandidates` | officer |
| action | `assignReview` (M2 발송) | officer |
| action | `addComment` (M3 발송) | expert — **담당 규정만** |
| action | `acceptDraft` / `rejectDraft` (M4 발송) | officer |
| action | `confirmLink` / `rejectLink` | officer |
| job | `dailyPipeline` → 파이프라인 실행 후 `sendDailyBrief` (M1) | 서버 |
| job | `dueReminder` (M5) | 서버 |

**권한은 서버에서 다시 확인한다.** 목업은 버튼을 숨기지만, 실제로는 `addComment`에서
`RegOwner`에 그 사용자가 그 규정 담당으로 있는지 다시 본다. 화면에서 숨기는 것은 편의이고
권한은 서버가 지킨다.

### 3.4 파이프라인 연결 — Python을 그대로 둔다

에이전트는 Python이고 Wasp는 Node다. **다시 쓰지 않는다.**

```
Wasp job (dailyPipeline, cron)
  └─ 자식 프로세스로:  python -m kic_agent.pipeline <오늘> --save
                       python -m kic_agent.brief <오늘>
  └─ 끝나면 findings 를 읽어 ReviewTask 를 만들고 M1 발송
```

- 법제처 API는 **등록 IP에서만** 응답한다. 그래서 파이프라인은 **등록 IP의 서버에서** 돌고,
  웹이 그것을 호출한다. 서버를 옮기면 IP를 다시 등록해야 한다(B12).
- DB는 SQLite로 시작해도 되지만 **웹과 동시 쓰기**가 생기면 PostgreSQL로 옮긴다.
  표 구조는 그대로, 경로만 바꾼다.

---

## 4. 지금 하지 않은 것 (의도적)

| 항목 | 왜 |
| --- | --- |
| **해외 제재 경로** | 범위에서 뺐다. 54개 버전 전수 조사에서 제재로 인한 내규 개정이 **0건**이었고(#019), 영향은 지침·시스템에 나타나 외부에서 관측할 수 없다 |
| React 컴포넌트 | 화면을 먼저 합의한다. 목업이 확정되면 그대로 옮긴다 |
| Wasp 스캐폴딩 | Node 18+·PostgreSQL이 필요하다. 화면 합의 후 착수 |
| 산출물 외부 발사 (PDF 메일) | M4까지는 링크만 보낸다. 외부 발송은 보안 검토가 먼저다 |

## 5. 다음 단계

1. **목업 검토** — 팀원과 화면·용어·버튼을 고친다. 고칠 것을 이 문서에 적는다.
2. 파이프라인 배선 마무리 — `run_day`에 flow 1(그날 공포 전체 + 신규 법령)과 flow 2(내규 변경 감지)를 붙인다.
3. Wasp 스캐폴딩 — `main.wasp`, 위 엔티티·라우트·job.
4. B12 — 서버 + 법제처 IP 등록 + 매일 스케줄.
