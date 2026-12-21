#!/usr/bin/env python3
"""매일 1회 실행 — 수집 → 감지 → 판정 → 검증 → 브리핑 (B12, 계획서 §1).

목적: 사람이 손대지 않아도 하루치가 돌아가게 한다. Windows 작업 스케줄러가 이 파일을 부른다.
사용: python scripts/daily.py                  오늘
      python scripts/daily.py 2024-07-02       그날
      python scripts/daily.py --no-fetch       법제처 호출 없이 (받아 둔 자료만)
      python scripts/daily.py --site           끝나고 데모 사이트도 다시 만든다
입력: data/kic.db, data/law/, .env 의 MOLEG_API_KEY
출력: analysis/briefings/<날짜>.md|.html, findings·change_events 적재, analysis/daily.log

**법제처 API는 등록한 IP에서만 응답한다**(#004). 그래서 이 스크립트는 **등록 IP를 가진 기계**
에서 돌아야 한다. 서버를 옮기면 그 서버 IP를 법제처에 다시 등록해야 한다(web/DEPLOY.md).
호출이 실패해도 **멈추지 않는다** — 받아 둔 법령과 내규로 flow 1a·2는 그대로 돌고, 그날 새로
공포된 법령(flow 1b)만 건너뛴다. 무엇을 건너뛰었는지 로그에 남긴다.

종료 코드:  0 정상 (판정이 없어도 정상 — 조용한 날이 기본값이다)
            1 실행 중 오류 (스케줄러가 실패로 표시한다)
"""
from __future__ import annotations

import sys
import traceback
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import brief, config  # noqa: E402
from kic_agent.pipeline import run_day  # noqa: E402
from kic_agent.store import db  # noqa: E402
from kic_agent.verify import Report  # noqa: E402

LOG = config.ANALYSIS / 'daily.log'


def log(msg: str) -> None:
    """화면과 로그 파일에 같이 남긴다. 스케줄러로 돌면 화면이 없으므로 파일이 유일한 기록이다.

    **화면 출력이 죽어도 로그는 남겨야 한다.** Windows 콘솔 기본 코드페이지(cp949)는
    `—`(em dash)를 못 찍어 `UnicodeEncodeError` 로 스크립트가 통째로 죽는다 — 매일 도는
    스케줄러에서 이건 '조용한 실패'가 된다. 파일은 UTF-8로 먼저 쓰고, 화면은 못 찍는 글자를
    바꿔서라도 찍는다. (`→`·`■` 는 cp949에 있어 멀쩡하다 — 죽는 것은 em dash 쪽이다, #037)
    """
    line = f'[{datetime.now():%Y-%m-%d %H:%M:%S}] {msg}'
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, 'a', encoding='utf-8') as f:
        f.write(line + '\n')
    try:
        print(line)
    except UnicodeEncodeError:
        enc = sys.stdout.encoding or 'utf-8'
        print(line.encode(enc, 'replace').decode(enc, 'replace'))


def fetch_today(day: str) -> str:
    """그날 공포된 법령 목록·본문을 받아 둔다 (flow 1b 의 입구).

    받아 두면 `pipeline.new_law_cached(day)` 가 참이 되어 갈래 C가 돈다.
    실패해도 예외를 올리지 않는다 — 무엇을 못 했는지 문자열로 돌려준다.
    """
    try:
        from kic_agent.sources import law_api
    except Exception as e:                                   # noqa: BLE001
        return f'법제처 클라이언트를 못 불러왔다: {e}'
    if not config.env('MOLEG_API_KEY'):
        return '.env 에 MOLEG_API_KEY 가 없다 — 그날 공포분(flow 1b)을 건너뛴다'
    try:
        got = law_api.fetch_day(day)
        n = len(got) if hasattr(got, '__len__') else 0
        return f'그날 공포분 {n}건 받음'
    except Exception as e:                                   # noqa: BLE001
        # 등록 IP가 아니거나 망이 끊긴 경우가 대부분이다. 멈추지 않는다.
        return (f'법제처 호출 실패 — flow 1b 를 건너뛴다 ({type(e).__name__}). '
                f'등록 IP에서 돌고 있는지 확인한다 (web/DEPLOY.md)')


def main(argv: list[str]) -> int:
    args = [a for a in argv if not a.startswith('--')]
    day = args[0] if args else date.today().isoformat()
    no_fetch = '--no-fetch' in argv
    make_site = '--site' in argv

    log(f'── 시작 {day} ' + ('(법제처 호출 생략)' if no_fetch else ''))
    if not config.DB_PATH.exists():
        log(f'  !! {config.DB_PATH} 가 없다. 먼저: python -m kic_agent.store.build --reset')
        return 1

    if not no_fetch:
        log('  수집: ' + fetch_today(day))

    rep = Report()
    with db.connect() as conn:
        found = run_day(day, conn=conn, save=True, verify_evidence=True, report=rep)
        b = brief.build(conn, day, findings=found)

    counts = b.counts()
    log(f'  감지 {counts["감지"]}건 / 수정 필요 등 {counts["수정 필요 등"]}건 / '
        f'영향 없음 {counts["영향 없음"]}건 / 확인 필요 {counts["확인 필요"]}건')
    if rep.quotes:
        log(f'  근거 검증: 원문 확인 {rep.verbatim}/{rep.quotes} '
            f'({rep.rate:.0%}) / 떨어짐 {rep.dropped}')
    for f in b.actions:
        log(f'    → [{brief.flow_of(f)}] {brief.title_of(f)} '
            f'{brief.VERDICT_LABEL.get(f.verdict, f.verdict)} '
            f'(기한 {f.due_date or "미정"}, 담당 {brief.routing_of(f.reg_id)})')
    if b.empty:
        log('  변화 없음 — 브리핑을 만들지 않았다 (조용한 날이 기본값이다)')
    else:
        log(f'  브리핑: {config.BRIEFINGS / day}.md / .html')

    if make_site:
        import build_site
        n = build_site.build()
        log(f'  데모 사이트 {n}쪽 → {ROOT / "site"}')

    log('── 끝')
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except Exception:                                        # noqa: BLE001
        log('  !! 실행 중 오류\n' + traceback.format_exc())
        raise SystemExit(1)
