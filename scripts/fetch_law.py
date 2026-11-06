#!/usr/bin/env python3
"""
법제처 Open API로 KIC 내규와 짝지을 상위 법령의 '버전별 전문'을 받아 저장한다.

목적: 내규 개정의 원인을 '날짜 근접'과 '문구 일치'로 판정하려면, 같은 시기 상위 법령이 어떻게 바뀌었는지 원문이 필요하다.
실행 위치: 반드시 법제처 API 신청 때 IP를 등록한 PC에서 실행 (Windows에서 그대로 동작, 표준 라이브러리만 사용)
사용: KIC_agent 폴더에서   python scripts/fetch_law.py           버전별 전문 수집
                          python scripts/fetch_law.py --probe   B2 API 기능 시험 (수집하지 않음)
인증: KIC_agent/.env 의 MOLEG_API_KEY (법제처 OC 값). 키는 화면·로그에 출력하지 않는다.
출력: data/law/<법령명>/<시행일자>_<MST>.json   버전별 전문
      data/law/index.csv                         받은 버전 목록
      data/law/raw/                              목록 조회 원본 응답 (디버깅용)
      data/law/raw/probe/                        --probe 시험 호출 원본 응답
      data/law/fetch_log.txt                     실행 기록
      data/law/probe_log.txt                     --probe 실행 기록
"""
import json, re, csv, sys, time, urllib.parse, urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'data' / 'law'
PROBE_DIR = OUT / 'raw' / 'probe'   # B2 시험 모드 원본 응답
SINCE = '20150101'          # 이 날짜 이후 시행된 버전만 받는다

# 받을 법령: (법령명, 짝지을 KIC 내규와 이유)
TARGETS = [
    ('공무원보수규정',            '임원보수규정 별표1 — "사장은 정무직공무원(차관) 연봉과 연계"'),
    ('국가공무원 복무규정',        '휴가세칙 제18조 육아시간 2024-12 개정'),
    ('공직자의 이해충돌 방지법',    '이해충돌 방지제도 운영세칙 2022-05 제정, 2025-01 개정'),
    ('공직자의 이해충돌 방지법 시행령', '이해충돌 방지제도 운영세칙'),
    ('보안업무규정',              '보안세칙 2023-03 비밀·암호자재취급인가 용어 변경'),
    ('한국투자공사법',            '내부통제기준 제1조 근거(공사법 제26조)'),
    ('한국투자공사법 시행령',       '내부통제기준 제1조 근거(시행령 제10조)'),
]

LOG = []
def log(msg):
    print(msg); LOG.append(msg)

def load_key():
    env = ROOT / '.env'
    for line in env.read_text(encoding='utf-8-sig').splitlines():
        if line.strip().startswith('#') or '=' not in line:
            continue
        k, v = line.split('=', 1)
        if k.strip() == 'MOLEG_API_KEY':
            return v.strip().strip('"').strip("'")
    sys.exit('.env 에 MOLEG_API_KEY 가 없습니다.')

KEY = None

def scrub(text):
    """저장 전에 OC 키를 지운다. 법제처 목록 응답의 `법령상세링크`가 호출 URL을 그대로 돌려주는데
    거기에 `OC=<키>`가 들어 있다(#009에서 저장 파일 10개에서 발견). 저장소에 키를 남기지 않는다."""
    return text.replace(KEY, '<OC>') if KEY else text


def write_response(path, text):
    path.write_text(scrub(text), encoding='utf-8')


def call(endpoint, **params):
    """법제처 DRF 호출. https 실패 시 http 재시도. 본문 문자열을 돌려준다."""
    params = {'OC': KEY, **params}
    q = urllib.parse.urlencode(params)
    last = None
    for base in ('https://www.law.go.kr/DRF/', 'http://www.law.go.kr/DRF/'):
        try:
            req = urllib.request.Request(base + endpoint + '?' + q, headers={'User-Agent': 'KIC-agent-research/0.1'})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode('utf-8', errors='replace')
        except Exception as e:
            last = e
    raise RuntimeError(f'{endpoint} 호출 실패: {type(last).__name__}: {last}')

def auth_error(text):
    return any(s in text for s in ('사용자 정보 검증에 실패', '미신청된 목록/본문', '등록된 IP', 'OC 값', '인증'))  \
        and len(text) < 3000

def walk(o):
    if isinstance(o, dict):
        yield o
        for v in o.values():
            yield from walk(v)
    elif isinstance(o, list):
        for v in o:
            yield from walk(v)

def norm(s):
    return re.sub(r'\s+', '', s or '')

def versions_from_json(text, name):
    """목록 응답(JSON)에서 (MST, 시행일자, 공포일자, 법령명) 추출"""
    try:
        data = json.loads(text)
    except Exception:
        return []
    out = []
    for d in walk(data):
        mst = d.get('법령일련번호') or d.get('MST') or d.get('lsiSeq')
        ef = d.get('시행일자') or d.get('efYd')
        nm = d.get('법령명한글') or d.get('법령명') or ''
        if mst and ef and norm(nm) == norm(name):
            out.append({'mst': str(mst), 'ef': str(ef).replace('-', '')[:8],
                        'prom': str(d.get('공포일자', '')), 'kind': d.get('현행연혁코드', '') or d.get('제개정구분명', '')})
    return out

def versions_from_html(text):
    """연혁 목록 HTML에서 링크 안의 MST/lsiSeq 와 efYd 추출"""
    out = []
    for m in re.finditer(r'(?:MST|lsiSeq)=(\d+)[^"\'<>]*?efYd=(\d{8})', text):
        out.append({'mst': m.group(1), 'ef': m.group(2), 'prom': '', 'kind': 'lsHistory'})
    for m in re.finditer(r'efYd=(\d{8})[^"\'<>]*?(?:MST|lsiSeq)=(\d+)', text):
        out.append({'mst': m.group(2), 'ef': m.group(1), 'prom': '', 'kind': 'lsHistory'})
    return out

def list_versions(name, raw_dir):
    """여러 방식으로 버전 목록을 모은다. 어떤 방식이 통했는지 로그에 남긴다.
    v2: lsHistory(HTML) 방식은 관련 법령(시행령·대법원규칙 등) 링크까지 잡아 다른 법령을 받아 와서 뺐다(#004).
    eflaw nw=1,2,3 목록만으로 2015년 이후 버전이 모두 잡혔다."""
    found = {}
    tries = [
        ('eflaw_nw123', 'lawSearch.do', dict(target='eflaw', type='JSON', query=name, nw='1,2,3', display=100)),
        ('eflaw_nw1',   'lawSearch.do', dict(target='eflaw', type='JSON', query=name, nw='1', display=100)),
        ('eflaw',       'lawSearch.do', dict(target='eflaw', type='JSON', query=name, display=100)),
        ('law',         'lawSearch.do', dict(target='law',   type='JSON', query=name, display=100)),
    ]
    for tag, ep, params in tries:
        try:
            text = call(ep, **params)
        except Exception as e:
            log(f'  [{tag}] 실패: {e}'); continue
        write_response(raw_dir / f'{norm(name)}__{tag}.{"html" if params["type"] == "HTML" else "json"}', text)
        if auth_error(text):
            log(f'  [{tag}] 인증 오류 응답: {text[:200]!r}')
            return None
        vs = versions_from_html(text) if params['type'] == 'HTML' else versions_from_json(text, name)
        new = 0
        for v in vs:
            if (v['mst'], v['ef']) not in found:
                found[(v['mst'], v['ef'])] = v; new += 1
        log(f'  [{tag}] 버전 {len(vs)}개 인식 (새로 {new}개)')
        time.sleep(0.3)
    return sorted(found.values(), key=lambda v: v['ef'])

def fetch_text(name, v, law_dir):
    path = law_dir / f'{v["ef"]}_{v["mst"]}.json'
    if path.exists() and path.stat().st_size > 1000:
        return 'cached', path
    for tag, params in (('eflaw', dict(target='eflaw', MST=v['mst'], efYd=v['ef'], type='JSON')),
                        ('law',   dict(target='law', MST=v['mst'], type='JSON'))):
        try:
            text = call('lawService.do', **params)
        except Exception as e:
            log(f'    {v["ef"]} [{tag}] 실패: {e}'); continue
        if auth_error(text) or len(text) < 500:
            log(f'    {v["ef"]} [{tag}] 응답 이상: {text[:150]!r}'); continue
        # v2: 받은 본문의 법령명이 대상과 같은지 확인 (다른 법령이면 저장하지 않음)
        try:
            got = json.loads(text)['법령']['기본정보'].get('법령명_한글', '')
        except Exception:
            got = ''
        if got and norm(got) != norm(name):
            log(f'    {v["ef"]} [{tag}] 다른 법령이 옴: {got} -> 건너뜀'); return 'NAME_MISMATCH', None
        write_response(path, text)
        return tag, path
    return None, None

# ──────────────────────────────────────────────────────────────────────
# B2 시험 모드 (python scripts/fetch_law.py --probe)
# 계획서 §4.1의 네 가지를 실제 호출로 확인한다.
#   ① 최신 공포 순 법령 목록 (그날 제정·개정된 법령 전체를 받는 방법)  ② 위임·하위 법령 조회
#   ③ 신구법 대비                                                    ④ 공직자의 이해충돌 방지법 공포일
# 원본 응답은 data/law/raw/probe/ 에 모두 남기고, 요약만 화면·로그에 쓴다.
# ──────────────────────────────────────────────────────────────────────

def list_promulgated(date, to_date=None):
    """그 날(또는 기간)에 공포된 법령 전체 목록. 매일 파이프라인 [1 수집]과 갈래 C의 입구.

    B2에서 확인한 것:
      - `ancYd` 는 `YYYYMMDD~YYYYMMDD` 범위 형식만 먹는다. 단일 값(`ancYd=20240702`)은 무시되고 전체가 온다.
      - target=law(현행법령)로 과거 날짜를 조회하면 그 뒤 다시 개정된 법령이 빠진다
        (2024-07-02: law 13건 vs eflaw nw=1,2,3 146건). 재생에는 target=eflaw + nw=1,2,3 를 쓴다.
      - display 최대 100 → page 를 넘겨 전부 받는다.
      - 같은 법령ID가 시행일자만 다르게 여러 번 나올 수 있다(공포 1건이 여러 시행일 조문을 담은 경우).
    """
    rng = f'{date}~{to_date or date}'
    rows, page = [], 1
    while page <= 50:
        text = call('lawSearch.do', target='eflaw', type='JSON', display=100,
                    nw='1,2,3', ancYd=rng, page=page)
        if auth_error(text):
            raise RuntimeError('인증/미신청 오류 — 이 PC의 IP가 등록돼 있는지 확인하세요.')
        try:
            got = json.loads(text)['LawSearch'].get('law') or []
        except Exception:
            break
        if isinstance(got, dict):
            got = [got]
        rows += got
        if len(got) < 100:
            break
        page += 1
        time.sleep(0.3)
    return rows


def summarize(text, kind):
    """응답 한 줄 요약. 인증 오류·빈 결과·HTML 오류 페이지를 구분한다."""
    if auth_error(text):
        return f'인증/미신청 오류 ({len(text)}바이트): {text[:120]!r}'
    if kind == 'JSON':
        try:
            data = json.loads(text)
        except Exception:
            head = text.strip()[:120].replace('\n', ' ')
            return f'JSON 아님 ({len(text)}바이트): {head!r}'
        top = list(data.keys())
        total = None
        names = []
        for d in walk(data):
            if total is None and 'totalCnt' in d:
                total = d['totalCnt']
            nm = d.get('법령명한글') or d.get('법령명') or d.get('법령명_한글')
            if nm:
                names.append(f"{nm}({d.get('공포일자') or d.get('공포일자_') or ''}/{d.get('시행일자') or ''}"
                             f"/{d.get('제개정구분명') or ''})")
        return (f'OK {len(text)}바이트 top={top} totalCnt={total} 항목 {len(names)}개\n'
                + '\n'.join('        - ' + n for n in names[:8]))
    head = re.sub(r'\s+', ' ', text)[:200]
    return f'{len(text)}바이트: {head!r}'


def probe_call(tag, endpoint, params, kind='JSON'):
    """시험 호출 1건 → (성공여부, 응답문자열). 원본은 probe 폴더에 저장."""
    shown = {k: v for k, v in params.items() if k != 'OC'}
    log(f'  [{tag}] {endpoint} {shown}')
    try:
        text = call(endpoint, **params)
    except Exception as e:
        log(f'        호출 실패: {e}')
        return False, ''
    ext = 'json' if kind == 'JSON' else ('html' if kind == 'HTML' else 'xml')
    write_response(PROBE_DIR / f'{tag}.{ext}', text)
    log('        ' + summarize(text, kind))
    time.sleep(0.4)
    return not auth_error(text), text


def probe():
    PROBE_DIR.mkdir(parents=True, exist_ok=True)
    log(f'■ B2 API 시험 {time.strftime("%Y-%m-%d %H:%M:%S")}')

    # ① 최신 공포 순 목록 — 매일 '그날 공포된 법령 전체'를 받는 방법을 찾는다.
    #    sort=ddes(공포일자 내림차순), ancYd=기간(YYYYMMDD~YYYYMMDD) 두 가지를 본다.
    log('\n① 최신 공포 순 법령 목록')
    probe_call('01_law_sort_ddes', 'lawSearch.do',
               dict(target='law', type='JSON', display=20, page=1, sort='ddes'))
    probe_call('02_law_ancYd_range', 'lawSearch.do',
               dict(target='law', type='JSON', display=100, sort='ddes', ancYd='20240701~20240710'))
    probe_call('03_law_ancYd_one', 'lawSearch.do',
               dict(target='law', type='JSON', display=100, sort='ddes', ancYd='20240702'))
    # 시행예정(nw=2)만 따로 — 시행 전 알림의 재료
    probe_call('04_eflaw_nw2_efdes', 'lawSearch.do',
               dict(target='eflaw', type='JSON', display=20, nw='2', sort='efdes'))

    # ② 위임·하위 법령 — 한국투자공사법에서 시행령·시행규칙·행정규칙으로 내려가기
    log('\n② 위임·하위 법령 조회')
    _, t = probe_call('05_kic_law_list', 'lawSearch.do',
                      dict(target='law', type='JSON', query='한국투자공사법', display=20))
    mst = law_id = ''
    try:
        for d in walk(json.loads(t)):
            if norm(d.get('법령명한글', '')) == norm('한국투자공사법'):
                mst = str(d.get('법령일련번호') or '')
                law_id = str(d.get('법령ID') or '')
                break
    except Exception:
        pass
    log(f'        → 한국투자공사법 MST={"있음" if mst else "없음"} 법령ID={"있음" if law_id else "없음"}')
    if mst:
        for tag, params in (
            ('06_lsDelegated_MST', dict(target='lsDelegated', type='JSON', MST=mst)),
            ('07_lsDelegated_ID', dict(target='lsDelegated', type='JSON', ID=law_id or mst)),
            ('08_lsStmd_MST', dict(target='lsStmd', type='JSON', MST=mst)),
        ):
            probe_call(tag, 'lawService.do', params)

    # ③ 신구법 대비 — target 이름이 문서마다 달라 후보를 차례로 시험한다.
    log('\n③ 신구법 대비')
    if mst:
        for tag, target in (('09_oldAndNew', 'oldAndNew'), ('10_lsNewOld', 'lsNewOld'),
                            ('11_thdCmp', 'thdCmp')):
            probe_call(tag, 'lawService.do', dict(target=target, type='JSON', MST=mst))

    # ④ 공직자의 이해충돌 방지법 공포일 (갈래 C 재생 기준일)
    log('\n④ 공직자의 이해충돌 방지법 공포일')
    _, t = probe_call('12_conflict_law', 'lawSearch.do',
                      dict(target='law', type='JSON', query='공직자의 이해충돌 방지법', display=20))
    try:
        for d in walk(json.loads(t)):
            if norm(d.get('법령명한글', '')) == norm('공직자의 이해충돌 방지법'):
                log(f'        → 공포일자={d.get("공포일자")} 시행일자={d.get("시행일자")} '
                    f'공포번호={d.get("공포번호")} 구분={d.get("제개정구분명")}')
    except Exception as e:
        log(f'        파싱 실패: {e}')
    # 연혁 전체(제정 포함)도 본다 — index.csv 에는 2015년 이후 시행분만 있다.
    probe_call('13_conflict_eflaw_all', 'lawSearch.do',
               dict(target='eflaw', type='JSON', query='공직자의 이해충돌 방지법', nw='1,2,3', display=100))

    # ⑤ 재생(replay) 모드에 쓸 수 있나 — '그 날 공포된 법령 전체'의 누락 여부
    #    target=law 은 현행법령이라, 그 뒤 다시 개정된 법령은 현재 공포일자로 바뀌어 빠질 수 있다.
    #    target=eflaw(연혁 포함)로 같은 날을 조회해 개수를 비교한다.
    log('\n⑤ 재생용: ancYd 단일일자 범위 / target=law vs eflaw 누락 비교 (2024-07-02)')
    counts = {}
    for tag, params in (
        ('14_law_ancYd_oneday', dict(target='law', type='JSON', display=100, ancYd='20240702~20240702')),
        ('15_eflaw_ancYd_oneday', dict(target='eflaw', type='JSON', display=100, nw='1,2,3',
                                       ancYd='20240702~20240702')),
    ):
        _, t = probe_call(tag, 'lawSearch.do', params)
        kinds = {}
        try:
            for d in walk(json.loads(t)):
                if d.get('법령명한글') and d.get('공포일자'):
                    kinds[d.get('법령구분명', '?')] = kinds.get(d.get('법령구분명', '?'), 0) + 1
        except Exception:
            pass
        counts[tag] = kinds
        log(f'        법령구분별: {kinds}')
    log(f'        → 누락 비교: law={sum(counts.get("14_law_ancYd_oneday", {}).values())}건, '
        f'eflaw={sum(counts.get("15_eflaw_ancYd_oneday", {}).values())}건')

    # 3단비교는 MST만으로는 빈 응답이었다 — ID/법령명으로도 시험
    if law_id:
        probe_call('16_thdCmp_ID', 'lawService.do', dict(target='thdCmp', type='JSON', ID=law_id))

    # ⑥ 갈래 C 재생 재료: 이해충돌방지법 공포일(2021-05-18)에 공포된 법령 전체
    #    display 최대 100이므로 page를 넘겨 전부 받는다.
    log('\n⑥ 2021-05-18(이해충돌방지법 공포일) 공포 법령 전체')
    day_rows = list_promulgated('20210518')
    kinds, acts = {}, []
    for r in day_rows:
        k = r.get('법령구분명', '?')
        kinds[k] = kinds.get(k, 0) + 1
        if k == '법률':
            acts.append(r)
    uniq = {r.get('법령ID') for r in day_rows}
    log(f'        {len(day_rows)}건 (법령ID 기준 {len(uniq)}개) 법령구분={kinds}')
    log(f'        법률 {len(acts)}건, 그중 제정 '
        f'{sum(1 for r in acts if r.get("제개정구분명") == "제정")}건: '
        + ', '.join(r['법령명한글'] for r in acts if r.get('제개정구분명') == '제정'))
    write_response(PROBE_DIR / '17_promulgated_20210518.json',
                   json.dumps(day_rows, ensure_ascii=False, indent=1))

    (OUT / 'probe_log.txt').write_text('\n'.join(LOG), encoding='utf-8')
    log(f'\n끝. 원본 응답 → {PROBE_DIR}, 기록 → {OUT / "probe_log.txt"}')


def main():
    global KEY
    KEY = load_key()
    OUT.mkdir(parents=True, exist_ok=True)
    if '--probe' in sys.argv:
        probe()
        return
    raw_dir = OUT / 'raw'; raw_dir.mkdir(exist_ok=True)
    log(f'시작 {time.strftime("%Y-%m-%d %H:%M:%S")}  (키 길이 {len(KEY)}, 키 값은 기록하지 않음)')
    rows = []
    for name, why in TARGETS:
        log(f'\n■ {name}  — {why}')
        vs = list_versions(name, raw_dir)
        if vs is None:
            log('인증 오류로 중단합니다. 이 PC의 IP가 open.law.go.kr 신청 정보에 등록돼 있는지 확인하세요.')
            break
        vs = [v for v in vs if v['ef'] >= SINCE]
        log(f'  {SINCE} 이후 시행 버전 {len(vs)}개 받기')
        law_dir = OUT / norm(name); law_dir.mkdir(exist_ok=True)
        for v in vs:
            how, path = fetch_text(name, v, law_dir)
            rows.append({'law': name, 'mst': v['mst'], 'effective': v['ef'], 'promulgated': v['prom'],
                         'kind': v['kind'], 'fetched_by': how or 'FAILED', 'file': path.name if path else ''})
            time.sleep(0.3)
        ok = sum(1 for r in rows if r['law'] == name and r['fetched_by'] != 'FAILED')
        log(f'  완료: {ok}/{len(vs)}')
    with open(OUT / 'index.csv', 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=['law', 'mst', 'effective', 'promulgated', 'kind', 'fetched_by', 'file'])
        w.writeheader(); w.writerows(rows)
    log(f'\n끝 {time.strftime("%Y-%m-%d %H:%M:%S")}  버전 {len(rows)}개 기록 -> {OUT / "index.csv"}')
    (OUT / 'fetch_log.txt').write_text('\n'.join(LOG), encoding='utf-8')

if __name__ == '__main__':
    main()
