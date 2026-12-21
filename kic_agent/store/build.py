"""data/ 의 원천 자료를 전부 읽어 data/kic.db 를 만든다.

목적: 재생·갈래 분석이 쓰는 입력을 한 번에 갖춘다. 내규는 **모든 버전**을 넣어야 과거 날짜 재생에서
     그 시점 문구를 꺼낼 수 있다(B3에서는 최신판만 넣었다).
사용: python -m kic_agent.store.build [--reset]
입력: data/<규정폴더>/*.pdf, data/law/<법령>/*.json, config/law_pool.json, analysis/backtest_seed.csv
출력: data/kic.db

단계
  1 regulations / reg_versions / reg_units      내규 모든 버전, 항 단위
  2 laws                                        config/law_pool.json 의 법령ID·소관부처·약칭
  3 law_versions / law_units / law_annexes       법제처 본문, 조·항·호 단위
  4 links (method=explicit)                      명시적 인용 (모든 내규 버전에서)
  5 links (method=manual)                        backtest_seed.csv 의 사람 확정 연결
  6 links (method=semantic)                      의미 검색 후보 (B13)
  7 law_edges (--edges)                          위임 사슬 간선 (법제처 API 필요)
"""
from __future__ import annotations

import csv
import json
import re
import sqlite3
import sys

from .. import config
from ..link import explicit
from ..parse import law_json
from ..parse.regulation_pdf import parse, split_hang, version_date
from . import db


def load_regulation_versions(conn: sqlite3.Connection) -> int:
    """내규 모든 버전의 조문을 항 단위로 넣는다."""
    n = 0
    for reg_id in sorted(config.REGULATIONS):
        folder = config.DATA / reg_id
        for ver, pdf in sorted((version_date(p.name), p) for p in folder.glob('*.pdf')
                               if version_date(p.name)):
            parsed = parse(pdf)
            # revised_on = PDF 머리말의 마지막 개정일(계획서 §3). 파일명은 월까지만 알려 주므로
            # 갈래 B를 '내규가 바뀐 날'에 돌리려면(flow 2) 이 값이 있어야 한다.
            # 정답표의 kic_revised_on 15건과 전부 일치하는 것을 확인했다(#029).
            conn.execute('INSERT OR REPLACE INTO reg_versions '
                         '(reg_id, version_date, revised_on, rev_no, file) '
                         'VALUES (?, ?, ?, ?, ?)',
                         (reg_id, ver, parsed.get('revised_on') or None,
                          parsed['rev_no'], pdf.name))
            rows = []
            for key in parsed['order']:
                art = parsed['articles'][key]
                for hang, text in split_hang(art['text']):
                    rows.append((reg_id, ver, key, art['title'], hang, text))
            conn.executemany('INSERT OR REPLACE INTO reg_units '
                             '(reg_id, version_date, article_key, title, hang, text) '
                             'VALUES (?, ?, ?, ?, ?, ?)', rows)
            n += len(rows)
    conn.commit()
    return n


def load_law_pool(conn: sqlite3.Connection) -> int:
    rows = [(v['law_id'], name, v.get('short_name'), v.get('ministry'), v.get('kind'))
            for name, v in explicit.vocabulary()['laws'].items() if (v or {}).get('law_id')]
    conn.executemany('INSERT OR REPLACE INTO laws (law_id, name, short_name, ministry, kind) '
                     'VALUES (?, ?, ?, ?, ?)', rows)
    conn.commit()
    return len(rows)


def load_law_versions(conn: sqlite3.Connection) -> int:
    n = 0
    for folder in sorted(p for p in config.LAW_DIR.iterdir()
                         if p.is_dir() and p.name not in config.NON_LAW_DIRS):
        for path in sorted(folder.glob('*.json')):
            try:
                v = law_json.load(path)
            except (KeyError, ValueError):
                continue        # 법령 본문이 아닌 응답 — 폴더 이름으로 걸러도 남는 것 대비
            if not v.law_id:
                continue
            conn.execute('INSERT OR IGNORE INTO laws (law_id, name, short_name, ministry, kind) '
                         'VALUES (?, ?, ?, ?, ?)',
                         (v.law_id, v.name, v.short_name, v.ministry, v.kind))
            conn.execute('INSERT OR REPLACE INTO law_versions '
                         '(law_id, mst, effective, promulgated, change_kind, reason_text) '
                         'VALUES (?, ?, ?, ?, ?, ?)',
                         (v.law_id, v.mst, v.effective, v.promulgated, v.change_kind, v.reason))
            conn.executemany(
                'INSERT OR REPLACE INTO law_units (law_id, mst, jo, jo_branch, hang, ho, '
                'jo_title, text, amend_tags, jo_key, moved_from, moved_to, changed_flag, '
                'unit_eff) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                [(v.law_id, v.mst, u.jo, u.jo_branch, u.hang, u.ho, u.jo_title, u.text,
                  ' '.join(u.tags), u.jo_key, u.moved_from, u.moved_to, u.changed_flag,
                  u.unit_eff) for u in v.units])
            conn.executemany(
                'INSERT OR REPLACE INTO law_annexes (law_id, mst, no, branch, kind, title, '
                'text, unit_eff) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
                [(v.law_id, v.mst, a.no, a.branch, a.kind, a.title, a.text, a.unit_eff)
                 for a in v.annexes])
            n += 1
    conn.commit()
    return n


def load_explicit_links(conn: sqlite3.Connection) -> int:
    """모든 내규 버전에서 명시적 인용을 뽑아 넣는다.

    버전마다 인용이 달라진다 — 이해충돌 세칙 제3조는 2022판이 `법 제2조제6호아목 및 영 제3조제3항`,
    2025판은 `법 제2조제6호`다. 같은 연결은 유일 색인이 걸러 준다.
    """
    n = 0
    for reg_id in sorted(config.REGULATIONS):
        for p in sorted((config.DATA / reg_id).glob('*.pdf')):
            if not version_date(p.name):
                continue
            for c in explicit.extract_regulation(p, reg_id):
                if db.add_link(conn, reg_id=c.reg_id, article_key=c.article_key, hang=c.hang,
                               law_id=c.law_id, target_reg_id=c.target_reg_id,
                               law_name=c.law_name, jo=c.jo, jo_branch=c.jo_branch,
                               hang_law=c.hang_law, ho_law=c.ho_law, mok_law=c.mok_law,
                               target_kind=c.target_kind, relation_type=c.relation_type,
                               method=c.method, status=c.status, evidence_reg=c.evidence_reg,
                               confidence=c.confidence,
                               note=f'via={c.via}; raw={c.raw_name}; ver={version_date(p.name)}'):
                    n += 1
    conn.commit()
    return n


# backtest_seed.csv 의 `law_unit` 표기 -> (조, 가지, 항, 호)
def parse_law_unit(text: str) -> tuple[int, int, int | None, int | None] | None:
    m = re.match(r'제\s*(\d+)\s*조(?:\s*의\s*(\d+))?', text or '')
    if not m:
        return None
    hang = re.search(r'제\s*(\d+)\s*항', text)
    ho = re.search(r'제\s*(\d+)\s*호', text)
    return (int(m.group(1)), int(m.group(2) or 0),
            int(hang.group(1)) if hang else None, int(ho.group(1)) if ho else None)


def parse_annex_no(text: str) -> str | None:
    """'별표 32 (차관 연봉)' -> '0032' (법제처 별표번호 네 자리)."""
    m = re.match(r'\s*별\s*표\s*(\d+)', text or '')
    return f'{int(m.group(1)):04d}' if m else None


def load_manual_links(conn: sqlite3.Connection) -> int:
    """`analysis/backtest_seed.csv` 의 연결을 method='manual' 로 넣는다.

    **왜 필요한가**: G1(휴가세칙 제18조 ↔ 복무규정 제20조⑤)과 G3는 내규 본문에 법령명이 적혀 있지
    않아 명시적 인용으로 안 잡힌다(#011 한계). 갈래 A가 돌려면 연결이 있어야 하므로, 사람이
    원문 대조로 확인한 정답표의 연결을 출발점으로 쓴다.
    **평가할 때 주의**: 이 연결은 '찾아낸 것'이 아니라 '주어진 것'이다. 연결을 스스로 찾는지는
    B13(의미 검색)에서 따로 재야 한다. method='manual' 로 구분해 두었다.
    """
    seed = config.ANALYSIS / 'backtest_seed.csv'
    if not seed.exists():
        return 0
    n = 0
    with open(seed, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            key = r['article_key']
            if '~' in key or '·' in key or key.startswith('('):
                continue        # 조문 범위·'해당 조문 없음'은 갈래 B에서 다룬다
            law_name = explicit.canonical_law(r['law_name'])
            law_id = explicit.law_id_of(law_name or '')
            spec = parse_law_unit(r['law_unit'])
            annex_no = parse_annex_no(r['law_unit'])
            if spec is None and annex_no is None:
                continue
            jo, branch, hang, ho = spec or (None, 0, None, None)
            items = config.NUMERIC_ITEMS.get(
                (r['reg_folder'], key, law_name or '', annex_no or ''))
            if db.add_link(conn, reg_id=r['reg_folder'], article_key=key, hang=0,
                           law_id=law_id, law_name=law_name,
                           jo=jo, jo_branch=branch, hang_law=hang, ho_law=ho,
                           law_annex_no=annex_no,
                           item_map=json.dumps(items, ensure_ascii=False) if items else None,
                           target_kind='law', relation_type=r['relation_type'],
                           method='manual',
                           status='confirmed' if r['label_status'] == 'confirmed' else 'candidate',
                           confidence=1.0,
                           note=f'backtest_seed {r["id"]} ({r["label_status"]})'):
                n += 1
    conn.commit()
    return n


def load_semantic_links(conn: sqlite3.Connection, topk: int = 5) -> int:
    """의미 검색으로 연결 후보를 만든다 (B13, 계획서 §4.6-6).

    명시적 인용이 못 잡는 준용·문구 차용 연결이 대상이다. 관계 유형을 'none'으로 본 후보는
    버린다 — 안 버리면 조문마다 상위 5개가 그대로 쌓여 연결 DB가 쓰레기로 찬다.
    status='candidate' 로 넣는다. 사람 확정 전에는 후보다(계획서 §4.4 경로 ③).
    """
    from ..link import semantic
    n = 0
    for reg_id in sorted(config.REGULATIONS):
        for c in semantic.propose_links(reg_id, topk=topk):
            if db.add_link(conn, reg_id=c.reg_id, article_key=c.article_key, hang=0,
                           law_id=c.law_id, law_name=c.law_name, jo=c.jo,
                           jo_branch=c.jo_branch, hang_law=c.hang_law,
                           target_kind='law', relation_type=c.relation_type,
                           method='semantic', status='candidate',
                           evidence_reg=c.evidence_reg, evidence_law=c.evidence_law,
                           confidence=c.confidence, note=c.rationale):
                n += 1
    conn.commit()
    return n


def load_delegation_edges(conn: sqlite3.Connection) -> int:
    """위임 사슬 간선 적재 (계획서 §4.4 경로 ②). 법령 하나당 API 1회 — 네트워크가 필요하다."""
    from ..link import delegation
    return delegation.load_edges(conn, verbose=False)


def build_all(conn: sqlite3.Connection, semantic_links: bool = True,
              delegation_edges: bool = False) -> dict:
    db.init_schema(conn)
    db.load_regulations(conn)
    report = {
        'reg_units': load_regulation_versions(conn),
        'laws(pool)': load_law_pool(conn),
        'law_versions': load_law_versions(conn),
        'links(explicit)': load_explicit_links(conn),
        'links(manual)': load_manual_links(conn),
    }
    if semantic_links:
        report['links(semantic)'] = load_semantic_links(conn)
    if delegation_edges:
        report['law_edges'] = load_delegation_edges(conn)
    return report


if __name__ == '__main__':
    if '--reset' in sys.argv and config.DB_PATH.exists():
        config.DB_PATH.unlink()
        config.say(f'지웠다: {config.DB_PATH}')
    with db.connect() as c:
        for step, n in build_all(c, semantic_links='--no-semantic' not in sys.argv,
                                 delegation_edges='--edges' in sys.argv).items():
            config.say(f'  {step:18s} {n}')
        config.say(f'\n{config.DB_PATH}')
        for table, n in db.counts(c).items():
            config.say(f'  {table:14s} {n}')
