# 배포 — 데모 URL · 법제처 IP 등록 · 매일 스케줄 (B12)

본선 제출물인 **데모 URL**과 **매일 자동 실행**. DEVLOG #034·#038.

> **데모 URL 둘 — 둘 다 살아 있다**
> · **서버판(권장): https://kic-regwatch.vercel.app/app/** — 결정 저장까지 (`web/DEPLOY_SERVER.md`)
> · 정적판(안전망): https://qqldir.github.io/KIC_agent/ — 읽기 전용, 서버가 죽어도 열린다

## 0. 핵심 제약 한 줄

**법제처 Open API는 신청 때 등록한 IP에서만 응답한다**(#004·#009). 그래서 **수집·판정은 등록
IP를 가진 기계에서** 돌고, **심사위원이 보는 화면은 그 기계에 둘 필요가 없다.**

```
[등록 IP 기계]  scripts/daily.py      매일 1회  수집 → 감지 → 판정 → 검증 → 브리핑
      ↓         scripts/build_site.py           브리핑 → 정적 사이트 site/
      ↓
[아무 호스팅]   site/                 데모 URL (정적, 외부 요청 0건)
```

사이트가 정적이라 **서버 사양·IP 등록 없이 데모 URL이 생긴다.** 올리는 곳이 바뀌어도
법제처에 다시 신고할 일이 없다.

---

## 1. 지금 바로 되는 것

```bash
python scripts/daily.py                 # 오늘치 (법제처 호출 포함)
python scripts/daily.py 2024-07-02 --no-fetch   # 과거 날짜 재생
python scripts/build_site.py            # 브리핑 → site/ (299쪽)
python -m http.server 8000 --directory site     # 로컬에서 열어 보기
```

확인된 동작 (2026-12-20, 이 PC):

| | 결과 |
| --- | --- |
| 법제처 호출 | **성공** — 등록 IP가 맞다 |
| 2024-07-02 재생 | 감지 2 / 수정 필요 1 / 영향 없음 2, 근거 **9/9** 원문 확인 |
| 브리핑·DB 적재 | `analysis/briefings/2024-07-02.*`, `findings` 3건 |
| 사이트 | **299쪽 2.1MB**, 모든 쪽 **외부 요청 0건** |

---

## 2. 데모 URL — **발급 완료** (2026-12-21, #038)

# https://qqldir.github.io/KIC_agent/

저장소를 **PUBLIC** 으로 전환하고 GitHub Pages로 게시했다. 전 쪽 HTTP 200, 외부 요청 0건.

**게시 방법** — `.github/workflows/pages.yml` 이 `site/` 를 그대로 올린다.
**CI는 빌드하지 않는다**: `build_site.py` 는 `data/kic.db`(커밋 안 됨)와 법제처 API(등록
IP에서만 응답)가 필요하다. 그래서 **등록 IP를 가진 이 PC에서 만들어 커밋**하고 CI는 게시만 한다.

사이트를 고친 뒤 반영하려면:

```bash
python -m kic_agent.brief 2015-01-01 2026-12-31 && python scripts/build_site.py
git add site/ && git commit -m "사이트 갱신" && git push
```

푸시하면 워크플로가 돌아 2~3분 안에 URL에 반영된다. 확인: `gh run list --limit 3`

> **함께 공개된 것** — 내규 PDF 64개 · 이사회 회의록 30개 · 법령 JSON 1,318개.
> 전부 ALIO·법제처 공개 자료지만 **B9(이용 조건)는 아직 확인하지 않았다.**
> 문제가 되면 비공개로 되돌리고 site 전용 공개 저장소로 옮긴다 — **그러면 URL이 바뀐다.**
>
> 전환 전 점검: 추적 파일 1,510개 + 커밋 히스토리 27개 전부 **비밀 유출 0건**.
> `REMOTE.md` 는 `.gitignore` 에 넣었다(Tailscale 주소·계정명이 적혀 있다).

**URL이 막힐 때의 대안**은 여전히 **시연 영상**이다(TODO T8). 발표장 망을 믿지 않는 편이 낫다.

## 3. 법제처 IP 등록 — **팀이 직접 해야 한다**

이것만은 코드로 대신할 수 없다.

**지금 등록된 IP** — 이 PC의 공인 IP다. 값은 저장소에 적지 않는다(`.env` 의 OC 키와 같은 이유).
아래 명령으로 언제든 확인한다:

```bash
python -c "import urllib.request;print(urllib.request.urlopen('https://api.ipify.org').read().decode())"
```

이 값이 법제처에 등록한 것과 다르면 수집이 실패한다.

**다시 등록해야 하는 때**

| 상황 | 필요한가 |
| --- | --- |
| 이 PC에서 계속 돌린다 | **아니오** (지금 동작 확인됨) |
| 인터넷 회선이 바뀐다 / 공유기를 바꾼다 | **예** — 공인 IP가 바뀐다 |
| 클라우드 서버로 옮긴다 | **예** — 그 서버의 고정 IP를 등록 |
| 데모 사이트만 외부에 올린다 | **아니오** — 정적이라 API를 안 부른다 |

**절차**
1. [법제처 국가법령정보 공동활용](https://open.law.go.kr) 로그인
2. 신청 내역에서 **사용 IP 변경/추가**
3. 승인까지 시간이 걸린다 — **마감 직전에 바꾸지 않는다**
4. 바뀐 뒤 확인: `python scripts/daily.py --no-fetch` 가 아닌 `python scripts/daily.py` 가
   `수집: 그날 공포분 N건 받음` 을 찍으면 성공. 실패하면 로그에
   `법제처 호출 실패 — flow 1b 를 건너뛴다` 가 남는다(**멈추지는 않는다**).

> 키(`MOLEG_API_KEY`)는 `.env` 에만 둔다. 화면·로그·커밋 어디에도 값을 남기지 않는다.
> 법제처 목록 응답의 `법령상세링크` 에 키가 섞여 돌아오므로 저장 전에 지운다(#010).

---

## 4. 매일 스케줄 — Windows 작업 스케줄러

`scripts/daily.py` 를 매일 한 번 부르면 된다. **등록 IP를 가진 이 PC에서** 돌린다.

**등록** (관리자 권한 PowerShell, 한 줄)

```powershell
schtasks /Create /TN "KIC-regwatch-daily" /SC DAILY /ST 07:30 /F /TR "cmd /c cd /d C:\Users\삐약이\KIC_agent && python scripts\daily.py >> analysis\daily.stdout.log 2>&1"
```

**확인·수동 실행·해제**

```powershell
schtasks /Query  /TN "KIC-regwatch-daily" /V /FO LIST
schtasks /Run    /TN "KIC-regwatch-daily"
schtasks /Delete /TN "KIC-regwatch-daily" /F
```

**무엇을 남기나** — `analysis/daily.log` (UTF-8). 화면 출력이 cp949로 죽어도 **로그는 남는다**
(스케줄러에서 '조용한 실패'가 되지 않게 그렇게 만들었다).

```
[2026-12-20 00:24:22] ── 시작 2024-07-02 (법제처 호출 생략)
[2026-12-20 00:24:23]   감지 2건 / 수정 필요 등 1건 / 영향 없음 2건 / 확인 필요 0건
[2026-12-20 00:24:23]   근거 검증: 원문 확인 9/9 (100%) / 떨어짐 0
[2026-12-20 00:24:23]     → [flow 1] 휴가세칙 제18조 수정 필요 (기한 2024-07-02, 담당 미확인)
```

**사이트까지 매일 갱신하려면** `--site` 를 붙인다. 올리는 것은 따로 해야 한다(호스팅마다 다름).

```powershell
schtasks /Create /TN "KIC-regwatch-daily" /SC DAILY /ST 07:30 /F /TR "cmd /c cd /d C:\Users\삐약이\KIC_agent && python scripts\daily.py --site >> analysis\daily.stdout.log 2>&1"
```

---

## 5. 아직 안 된 것 (정직하게)

| 항목 | 상태 |
| --- | --- |
| ~~데모 URL 실제 발급~~ | **✅ 완료 (#038)** — 저장소 공개 전환 + GitHub Pages |
| **B9 자료 재배포 조건** | **미확인.** 공개 전환으로 내규 PDF·회의록·법령 JSON이 함께 공개됐다 |
| **메일 발송** | `web/README.md` 의 M1~M5는 **설계만** 있다. Wasp 이관 때 붙인다 |
| **사람 결정 화면** | 사이트는 **읽기 전용**이다. 코멘트·승인은 목업에만 있다 |
| 갈래 C 매일 수집 | 동작하지만 재생 표본은 2021-05-18 하루뿐이다(B23) |

## 6. 마감 전 점검표

- [ ] `python scripts/daily.py` 가 **법제처 호출에 성공**하는가 (등록 IP)
- [ ] `python scripts/build_site.py` 후 `site/index.html` 이 열리는가
- [ ] 저장소에 `.env`·`data/kic.db` 가 **없는가**
- [x] 호스팅을 정하고 `site/` 를 올렸는가 → **데모 URL 확보** (#038)
- [ ] 데모 URL이 막힐 때를 대비한 **시연 영상**이 있는가
- [ ] 작업 스케줄러가 등록되고 `analysis/daily.log` 에 기록이 남는가
