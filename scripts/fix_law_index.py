#!/usr/bin/env python3
"""
data/law/ 정리: 파일 안의 실제 법령명·시행일자로 index.csv를 다시 만들고, 엉뚱한 폴더에 든 파일을 제자리로 옮긴다. (#004)

배경: fetch_law.py v1의 마지막 목록 방식(lsHistory HTML)이 관련 법령(시행령, 대법원규칙 등)의 링크까지 잡아,
      17개 파일이 다른 법령인데 대상 법령 폴더에 저장됐다. 파일 내용(기본정보.법령명_한글)이 진실이다.
사용: python3 scripts/fix_law_index.py      (여러 번 돌려도 같은 결과)
"""
import csv, json, re, shutil
from pathlib import Path
ROOT = Path(__file__).resolve().parent.parent
LAW = ROOT / 'data' / 'law'
TARGET_DIRS = {re.sub(r'\s+', '', p.name) for p in LAW.iterdir() if p.is_dir() and p.name not in ('raw', '_other')}

def norm(s): return re.sub(r'\s+', '', s or '')

rows, moved = [], []
for f in sorted(LAW.glob('*/*.json')):
    if f.parent.name == 'raw':
        continue
    b = json.loads(f.read_text(encoding='utf-8'))['법령']['기본정보']
    name, ef, prom = b.get('법령명_한글', ''), b.get('시행일자', ''), b.get('공포일자', '')
    kind = b.get('제개정구분', {}); kind = kind.get('content', '') if isinstance(kind, dict) else kind
    dest_dir = LAW / norm(name) if norm(name) in TARGET_DIRS else LAW / '_other'
    if f.parent != dest_dir:
        dest_dir.mkdir(exist_ok=True)
        dest = dest_dir / f.name
        if dest.exists():
            dest = dest_dir / (f.stem + '_dup.json')
        shutil.move(str(f), str(dest)); moved.append(f'{f.parent.name}/{f.name} -> {dest_dir.name}/ ({name})'); f = dest
    if dest_dir.name == '_other':
        continue
    mst = f.stem.split('_')[1] if '_' in f.stem else ''
    rows.append({'law': name, 'mst': mst, 'effective': ef, 'promulgated': prom, 'kind': kind,
                 'fetched_by': 'eflaw', 'file': f.name})
# 같은 법령·시행일 중복 제거
seen, uniq = set(), []
for r in sorted(rows, key=lambda r: (r['law'], r['effective'], r['mst'])):
    k = (norm(r['law']), r['effective'], r['mst'])
    if k not in seen:
        seen.add(k); uniq.append(r)
with open(LAW / 'index.csv', 'w', newline='', encoding='utf-8-sig') as fo:
    w = csv.DictWriter(fo, fieldnames=['law', 'mst', 'effective', 'promulgated', 'kind', 'fetched_by', 'file'])
    w.writeheader(); w.writerows(uniq)
print(f'이동 {len(moved)}건'); print('\n'.join(moved))
from collections import Counter
print(Counter(r['law'] for r in uniq))
