#!/usr/bin/env python3
"""config/law_pool.json 의 법령명을 법제처에서 조회해 법령ID·종류·소관부처·약칭을 채운다.

목적: 연결 DB의 `links.law_id`를 채우려면 법령명 -> 법령ID 가 필요하다. 법령ID는 버전이 바뀌어도
      같으므로(계획서 §3) 조문 정체성의 기준이 된다. 법령명약칭도 함께 받아 인용 추출의 별칭으로 쓴다.
실행 위치: 법제처 API 신청 때 IP를 등록한 PC (scripts/fetch_law.py 와 같다)
사용: KIC_agent 폴더에서   python scripts/resolve_law_names.py
                          python scripts/resolve_law_names.py --db   data/kic.db 의 laws 표에도 넣는다
입력: config/law_pool.json 의 `laws` 키 (법령명)
출력: config/law_pool.json 갱신 (law_id, kind, ministry, short_name, resolved_on)
      못 찾은 이름은 값을 비워 두고 화면에 적는다.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import fetch_law as F  # noqa: E402  (scripts/ 안에서 import)

from kic_agent import config  # noqa: E402


def lookup(name):
    """법령명 정확 일치로 현행 법령 1건을 찾는다. 연혁까지 보고 가장 최근 공포분을 쓴다."""
    for params in (dict(target='law', type='JSON', query=name, display=50),
                   dict(target='eflaw', type='JSON', query=name, nw='1,2,3', display=50)):
        try:
            text = F.call('lawSearch.do', **params)
        except Exception as e:
            config.say(f'    호출 실패: {e}')
            continue
        if F.auth_error(text):
            raise RuntimeError('인증/미신청 오류 — 이 PC의 IP 등록을 확인하세요.')
        try:
            rows = json.loads(text)['LawSearch'].get('law') or []
        except Exception:
            continue
        if isinstance(rows, dict):
            rows = [rows]
        # '·'와 'ㆍ'를 섞어 쓰므로 둘 다 지우고 맞춘다
        def key(s):
            return F.norm(s).replace('ㆍ', '·')
        exact = [r for r in rows if key(r.get('법령명한글', '')) == key(name)]
        if exact:
            return max(exact, key=lambda r: str(r.get('공포일자', '')))
        time.sleep(0.3)
    return None


def main():
    F.KEY = F.load_key()
    pool = json.loads(config.LAW_POOL.read_text(encoding='utf-8'))
    today = time.strftime('%Y-%m-%d')
    missing = []
    for name in list(pool['laws']):
        info = pool['laws'][name] or {}
        if info.get('law_id'):
            continue
        row = lookup(name)
        if not row:
            missing.append(name)
            config.say(f'  ✗ {name}')
            continue
        pool['laws'][name] = {
            'law_id': str(row['법령ID']),
            'kind': row.get('법령구분명', ''),
            'ministry': row.get('소관부처명', ''),
            'short_name': (row.get('법령약칭명') or '').strip(),
            'resolved_on': today,
        }
        config.say(f'  ✓ {name} -> 법령ID {row["법령ID"]} / {row.get("법령구분명")} / {row.get("소관부처명")}'
              + (f' / 약칭 {row["법령약칭명"]}' if (row.get('법령약칭명') or '').strip() else ''))
        time.sleep(0.3)

    config.LAW_POOL.write_text(json.dumps(pool, ensure_ascii=False, indent=2) + '\n',
                              encoding='utf-8')
    found = sum(1 for v in pool['laws'].values() if (v or {}).get('law_id'))
    config.say(f'\n{found}/{len(pool["laws"])}개 해결 -> {config.LAW_POOL}')
    if missing:
        config.say('못 찾음: ' + ', '.join(missing))

    if '--db' in sys.argv:
        from kic_agent.store import db
        with db.connect() as conn:
            db.init_schema(conn)
            conn.executemany(
                'INSERT OR REPLACE INTO laws (law_id, name, short_name, ministry, kind) '
                'VALUES (?, ?, ?, ?, ?)',
                [(v['law_id'], name, v.get('short_name'), v.get('ministry'), v.get('kind'))
                 for name, v in pool['laws'].items() if (v or {}).get('law_id')])
            conn.commit()
            config.say(f'laws 표: {conn.execute("SELECT count(*) FROM laws").fetchone()[0]}건')


if __name__ == '__main__':
    main()
