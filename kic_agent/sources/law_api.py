"""법제처 Open API 클라이언트 (계획서 §4.1).

목적: 매일 파이프라인의 수집 단계. 그날 공포된 법령 목록과 본문을 받아 디스크에 캐시한다.
사용: `from kic_agent.sources import law_api`
      `law_api.list_promulgated('2021-05-18')`      그날 공포된 법령 전체
      `law_api.get_body(mst, efYd)`                 본문 (디스크 캐시)
      python -m kic_agent.sources.law_api 2021-05-18    그날 공포분 목록 + 본문 받기
입력: .env 의 MOLEG_API_KEY (법제처 OC). **등록 IP(사용자 PC)에서만 응답한다.**
출력: data/law/new/<YYYY-MM-DD>/list.json, <MST>_<시행일>.json

동작 확인된 호출 형식은 계획서 §4.1 표에 있다(#009). 특히
  - `ancYd` 는 `YYYYMMDD~YYYYMMDD` 범위 형식만 먹는다. 단일 값은 필터가 무시된다.
  - 과거 날짜에 `target=law`(현행법령)를 쓰면 안 된다 — 그 뒤 다시 개정된 법령이 빠진다
    (2024-07-02: law 13건 vs eflaw nw=1,2,3 146건).
  - `display` 최대 100 -> `page` 를 넘겨 전부 받는다.
보안: 저장 전에 OC 키를 지운다 — 목록 응답의 `법령상세링크`가 호출 URL을 그대로 돌려준다(#010).
"""
from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .. import config

BASES = ('https://www.law.go.kr/DRF/', 'http://www.law.go.kr/DRF/')
NEW_DIR = config.LAW_DIR / 'new'
AUTH_HINTS = ('사용자 정보 검증에 실패', '미신청된 목록/본문', '등록된 IP', 'OC 값', '인증')


class AuthError(RuntimeError):
    """인증·IP 미등록. 이 PC의 IP가 법제처 신청 정보에 등록돼 있는지 확인한다."""


def _key() -> str:
    return config.require_env('MOLEG_API_KEY')


def scrub(text: str) -> str:
    """저장 전에 OC 키를 지운다."""
    key = config.env('MOLEG_API_KEY')
    return text.replace(key, '<OC>') if key else text


def _auth_error(text: str) -> bool:
    return any(h in text for h in AUTH_HINTS) and len(text) < 3000


def call(endpoint: str, **params) -> str:
    params = {'OC': _key(), **params}
    query = urllib.parse.urlencode(params)
    last = None
    for base in BASES:
        try:
            request = urllib.request.Request(
                base + endpoint + '?' + query,
                headers={'User-Agent': 'KIC-agent/0.1'})
            with urllib.request.urlopen(request, timeout=60) as response:
                text = response.read().decode('utf-8', errors='replace')
            if _auth_error(text):
                raise AuthError(f'{endpoint} 인증/미신청 오류 — 등록 IP를 확인하세요.')
            return text
        except AuthError:
            raise
        except Exception as e:                       # noqa: BLE001
            last = e
    raise RuntimeError(f'{endpoint} 호출 실패: {type(last).__name__}: {last}')


def _as_list(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def list_promulgated(date: str, to_date: str | None = None, use_cache: bool = True) -> list[dict]:
    """그 날(또는 기간)에 공포된 법령 전체 목록. 매일 수집과 갈래 C의 입구.

    같은 `법령ID`가 시행일자만 달라 여러 번 올 수 있다(공포 1건이 시행일을 나눠 담은 경우).
    중복 제거는 부르는 쪽에서 `(법령ID, 시행일자)` 기준으로 한다.
    """
    day = date.replace('-', '')
    cache = NEW_DIR / _iso(day) / 'list.json'
    if use_cache and to_date is None and cache.exists():
        return json.loads(cache.read_text(encoding='utf-8'))

    rng = f'{day}~{(to_date or date).replace("-", "")}'
    rows, page = [], 1
    while page <= 50:
        text = call('lawSearch.do', target='eflaw', type='JSON', display=100,
                    nw='1,2,3', ancYd=rng, page=page)
        search = json.loads(text).get('LawSearch') or {}
        if 'totalCnt' not in search: raise ValueError('Missing LawSearch total')
        got = _as_list(search.get('law'))
        rows += got
        if len(rows) == int(search['totalCnt']): break
        if len(got) < 100: raise ValueError('Incomplete LawSearch response')
        page += 1
        time.sleep(0.3)
    if to_date is None:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(scrub(json.dumps(rows, ensure_ascii=False, indent=1)), encoding='utf-8')
    return rows


def get_body(mst: str, effective: str, day: str | None = None,
             expect_name: str | None = None) -> dict | None:
    """법령 본문 (디스크 캐시). `expect_name` 을 주면 법령명이 다르면 버린다(#004 교훈)."""
    folder = NEW_DIR / (_iso(day.replace('-', '')) if day else 'misc')
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f'{mst}_{effective}.json'
    if path.exists() and path.stat().st_size > 500:
        return json.loads(path.read_text(encoding='utf-8'))
    text = call('lawService.do', target='eflaw', type='JSON', MST=mst, efYd=effective)
    try:
        data = json.loads(text)
    except Exception:
        return None
    got = ((data.get('법령') or {}).get('기본정보') or {}).get('법령명_한글', '')
    if expect_name and _norm(got) != _norm(expect_name):
        return None
    path.write_text(scrub(text), encoding='utf-8')
    return data


DELEG_DIR = config.LAW_DIR / 'delegated'


def delegated(mst: str, law_id: str | None = None, use_cache: bool = True) -> dict | None:
    """위임·인용 조문 정보 (`target=lsDelegated`). 디스크 캐시.

    법제처가 조문별 인용을 `조항호목`까지 구조화해 준다(#009). 응답 구조:
      `lsDelegated.법령.위임조문정보[] = {조정보: {조문번호, 조문제목},
                                        위임정보: {위임구분, 위임법령제목, 위임법령일련번호,
                                                  위임법령조문정보|위임규정조문정보: [...]}}`
    `조정보`·`조항호목`이 **출처**(조회한 법령의 조문), `위임법령조문번호`가 **대상**이다.
    """
    DELEG_DIR.mkdir(parents=True, exist_ok=True)
    path = DELEG_DIR / f'{mst}.json'
    if use_cache and path.exists() and path.stat().st_size > 200:
        return json.loads(path.read_text(encoding='utf-8'))
    params = dict(target='lsDelegated', type='JSON', MST=mst)
    if law_id:
        params['ID'] = law_id
    text = call('lawService.do', **params)
    try:
        data = json.loads(text)
    except Exception:
        return None
    path.write_text(scrub(text), encoding='utf-8')
    return data


def _norm(s: str) -> str:
    return re.sub(r'\s+', '', s or '')


def _iso(yyyymmdd: str) -> str:
    s = yyyymmdd.replace('-', '')
    return f'{s[:4]}-{s[4:6]}-{s[6:8]}'


def fetch_day(date: str, kinds: tuple[str, ...] = ('법률', '대통령령'),
              sleep: float = 0.3, verbose: bool = True) -> list[dict]:
    """그날 공포분 목록을 받고, 지정한 법령구분의 본문까지 받아 캐시한다 -> 목록 행 + 'path'."""
    rows = list_promulgated(date)
    seen, out = set(), []
    for row in rows:
        key = (row.get('법령ID'), row.get('시행일자'))
        if key in seen:
            continue
        seen.add(key)
        if kinds and row.get('법령구분명') not in kinds:
            out.append(row)
            continue
        body = get_body(str(row['법령일련번호']), str(row['시행일자']), day=date,
                        expect_name=row.get('법령명한글'))
        row = dict(row, path=str(
            NEW_DIR / _iso(date.replace('-', '')) / f'{row["법령일련번호"]}_{row["시행일자"]}.json')
            if body else '')
        out.append(row)
        time.sleep(sleep)
    if verbose:
        got = sum(1 for r in out if r.get('path'))
        print(f'{date}: 공포 {len(rows)}건 / 중복 제거 {len(out)}건 / 본문 받음 {got}건')
    return out


if __name__ == '__main__':
    import sys
    if len(sys.argv) < 2:
        sys.exit('사용: python -m kic_agent.sources.law_api <YYYY-MM-DD>')
    fetch_day(sys.argv[1])
