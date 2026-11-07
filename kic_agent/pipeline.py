"""매일 파이프라인과 과거 날짜 재생 (계획서 §4.13).

목적: 하루치 수집 -> 변경 감지 -> 갈래 분석 -> 판정 저장을 한 함수로 돌린다.
     같은 함수를 과거 날짜로 하루씩 돌리는 것이 백테스트다(계획서 §1 '재생 모드').
사용: `from kic_agent.pipeline import run_day, run_range`
      python -m kic_agent.pipeline 2024-06-25 2024-07-10
입력: data/kic.db (kic_agent.store.build 로 만든 것), data/law/
출력: Finding 목록. `--db` 로 돌리면 change_events / findings 표에도 쌓는다.

재생(replay)에서 보이는 것을 제한한다: **그 날짜까지 공포된 자료만** 쓴다.
  - 법령: `index.csv` 의 공포일이 그 날짜인 버전만 감지한다(미래 버전은 보이지 않는다).
  - KIC 내규: 그 날짜 이전의 가장 최근 버전 문구를 쓴다(`a_law_change.reg_text_as_of`).
M0 범위: 갈래 A만, LLM 없이 규칙으로. 갈래 B·C와 브리핑은 다음 단계.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import date, timedelta

from . import config
from .branches import a_law_change
from .branches.a_law_change import Finding
from .detect import changes
from .store import db


def _dates(start: str, end: str):
    d, last = date.fromisoformat(start), date.fromisoformat(end)
    while d <= last:
        yield d.isoformat()
        d += timedelta(days=1)


def run_day(day: str, conn: sqlite3.Connection | None = None, replay: bool = True,
            save: bool = False, law_names: list[str] | None = None) -> list[Finding]:
    """하루치. `day` = 'YYYY-MM-DD'. replay=True 면 그 날짜 기준으로만 본다."""
    own = conn is None
    conn = conn or db.connect()
    try:
        findings: list[Finding] = []
        for change in changes.promulgated_on(day, law_names):
            if change.is_new_law:
                # 제정은 갈래 C 대상 (B14). 지금은 감지만 기록한다.
                if save:
                    _save_event(conn, day, change, source='new_law')
                continue
            if save:
                _save_event(conn, day, change, source='law')
            got = a_law_change.analyze(conn, change, as_of=day)
            findings += got
            if save:
                _save_findings(conn, day, change, got)
        return findings
    finally:
        if own:
            conn.close()


def run_range(start: str, end: str, conn: sqlite3.Connection | None = None,
              save: bool = False, law_names: list[str] | None = None,
              verbose: bool = False) -> list[Finding]:
    """구간을 하루씩 재생. 백테스트가 이것이다."""
    own = conn is None
    conn = conn or db.connect()
    try:
        out: list[Finding] = []
        for day in _dates(start, end):
            got = run_day(day, conn=conn, replay=True, save=save, law_names=law_names)
            if verbose:
                detected = changes.promulgated_on(day, law_names)
                if detected or got:
                    print(f'[{day}] 공포 {len(detected)}건 / 판정 {len(got)}건')
                    for c in detected:
                        print(f'    · {c.summary()}')
                    for f in got:
                        print(f'    → {f.reg_id} {f.article_key} {f.verdict} '
                              f'({f.relation_type}, {f.law_name} {f.law_unit})')
            out += got
        return out
    finally:
        if own:
            conn.close()


def _save_event(conn, day: str, change, source: str) -> int:
    cur = conn.execute(
        'INSERT INTO change_events (detected_on, source, object_id, version_key, promulgated, '
        'effective, diff_json) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (day, source, change.law_id, change.new.mst, change.promulgated, change.effective,
         json.dumps({'summary': change.summary(),
                     'units': [{'kind': u.kind, 'label': u.label, 'tidy_only': u.tidy_only}
                               for u in change.units]}, ensure_ascii=False)))
    conn.commit()
    return cur.lastrowid


def _save_findings(conn, day: str, change, findings: list[Finding]) -> None:
    event = conn.execute(
        'SELECT event_id FROM change_events WHERE detected_on = ? AND object_id = ? '
        'AND version_key = ? ORDER BY event_id DESC LIMIT 1',
        (day, change.law_id, change.new.mst)).fetchone()
    event_id = event['event_id'] if event else None
    conn.executemany(
        'INSERT INTO findings (event_id, reg_id, article_key, hang, verdict, relation_type, '
        'rationale, evidence_json, draft_text, due_date, confidence, branch) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [(event_id, f.reg_id, f.article_key, f.hang, f.verdict, f.relation_type, f.rationale,
          json.dumps({'law': f.evidence_law, 'reg': f.evidence_reg, 'law_unit': f.law_unit,
                      'law_name': f.law_name, 'link_method': f.link_method},
                     ensure_ascii=False),
          f.draft_text, f.due_date, f.confidence, f.branch) for f in findings])
    conn.commit()


if __name__ == '__main__':
    import sys

    args = [a for a in sys.argv[1:] if not a.startswith('--')]
    save = '--save' in sys.argv
    if len(args) == 1:
        args.append(args[0])
    if len(args) != 2:
        sys.exit('사용: python -m kic_agent.pipeline <시작일> [끝일] [--save]\n'
                 '예:   python -m kic_agent.pipeline 2024-06-25 2024-07-10')
    if not config.DB_PATH.exists():
        sys.exit(f'{config.DB_PATH} 가 없다. 먼저: python -m kic_agent.store.build --reset')
    found = run_range(args[0], args[1], save=save, verbose=True)
    print(f'\n판정 {len(found)}건')
    for verdict in ('needs_change', 'no_impact', 'needs_review'):
        rows = [f for f in found if f.verdict == verdict]
        if rows:
            print(f'  {verdict}: {len(rows)}건')
            for f in rows:
                print(f'    {f.reg_id} {f.article_key} <- {f.law_name} {f.law_unit} '
                      f'({f.relation_type}/{f.link_method}, 기한 {f.due_date})')
                print(f'      {f.rationale}')
