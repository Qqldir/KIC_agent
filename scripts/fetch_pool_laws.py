#!/usr/bin/env python3
"""config/law_pool.json 의 분야별 후보 법령 중 아직 안 받은 것의 현행 본문을 받는다.

목적: 의미 검색(B13) 평가를 현실적으로 하려면 후보 풀에 '정답이 아닌 법령'이 충분히 있어야 한다.
     지금 data/law/ 에는 #004에서 고른 7개뿐이라 풀이 너무 좁다(정답을 안 찾아도 맞는 것처럼 보인다).
실행 위치: 법제처 API 신청 때 IP를 등록한 PC
사용: python scripts/fetch_pool_laws.py            현행 1개 버전씩
      python scripts/fetch_pool_laws.py --all      연혁 전부 (느리다)
입력: config/law_pool.json 의 `laws`
출력: data/law/<법령명>/<시행일>_<MST>.json, data/law/index.csv 갱신
"""
import csv
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'scripts'))

import fetch_law as F  # noqa: E402

from kic_agent import config  # noqa: E402


def main():
    F.KEY = F.load_key()
    want_all = '--all' in sys.argv
    pool = json.loads(config.LAW_POOL.read_text(encoding='utf-8'))['laws']
    index_path = config.LAW_DIR / 'index.csv'
    rows = []
    if index_path.exists():
        with open(index_path, encoding='utf-8-sig') as f:
            rows = list(csv.DictReader(f))
    have = {(r['law'], r['effective']) for r in rows}

    added = 0
    for name in pool:
        folder = config.LAW_DIR / F.norm(name)
        existing = list(folder.glob('*.json')) if folder.exists() else []
        if existing and not want_all:
            continue
        print(f'■ {name}')
        versions = F.list_versions(name, config.LAW_DIR / 'raw')
        if versions is None:
            print('  인증 오류로 중단')
            break
        if not want_all:
            versions = versions[-1:]          # 가장 최근 시행분 하나
        folder.mkdir(parents=True, exist_ok=True)
        for v in versions:
            how, path = F.fetch_text(name, v, folder)
            if path and (name, v['ef']) not in have:
                rows.append({'law': name, 'mst': v['mst'], 'effective': v['ef'],
                             'promulgated': v['prom'], 'kind': v['kind'],
                             'fetched_by': how or 'FAILED', 'file': path.name})
                have.add((name, v['ef']))
                added += 1
            time.sleep(0.3)
        print(f'  받음 {len(versions)}개')

    with open(index_path, 'w', newline='', encoding='utf-8-sig') as f:
        w = csv.DictWriter(f, fieldnames=['law', 'mst', 'effective', 'promulgated', 'kind',
                                          'fetched_by', 'file'])
        w.writeheader()
        w.writerows(sorted(rows, key=lambda r: (r['law'], r['effective'])))
    print(f'\n새로 {added}개 추가 -> {index_path} (전체 {len(rows)}줄)')


if __name__ == '__main__':
    main()
