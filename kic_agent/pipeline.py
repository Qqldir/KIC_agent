"""매일 파이프라인과 과거 날짜 재생 (계획서 §4.13).

목적: 하루치 수집 -> 변경 감지 -> 갈래 분석 -> 판정 저장을 한 함수로 돌린다.
     같은 함수를 과거 날짜로 하루씩 돌리는 것이 백테스트다(계획서 §1 '재생 모드').
사용: `from kic_agent.pipeline import run_day, run_range`
      python -m kic_agent.pipeline 2024-06-25 2024-07-10
입력: data/kic.db (kic_agent.store.build 로 만든 것), data/law/
출력: Finding 목록. `--db` 로 돌리면 change_events / findings 표에도 쌓는다.

**두 flow를 한 흐름으로 돌린다** (2026-12-07 범위 결정, #031).

  flow 1  상위법령이 바뀌었다 -> 영향 조문과 수정안
      1a 기존 법령 개정  `branches/a_law_change`  (연결 DB 조회 + 용어 치환 + 위임 사슬)
      1b 새로 제정된 법령 `branches/c_new_law`    (관련성 2단계 판정 -> '내규 신설 필요')
  flow 2  KIC 내규가 바뀌었다 -> 상위 법령과의 정합성
         `branches/b_reg_change`  (인용 깨짐·문구 지연·규범 요소·용어 급변·의무 누락)

해외 제재 경로는 **범위 밖이다** — 내규 54개 버전 전수 조사에서 제재로 인한 개정이 0건이었고,
영향은 지침·시스템에 나타나 외부에서 관측할 수 없다(#019).

재생(replay)에서 보이는 것을 제한한다: **그 날짜까지 공포된 자료만** 쓴다.
  - 법령: `index.csv` 의 공포일이 그 날짜인 버전만 감지한다(미래 버전은 보이지 않는다).
  - KIC 내규: 그 날짜 이전의 가장 최근 버전 문구를 쓴다(`a_law_change.reg_text_as_of`).
  - 그 시점에 없던 내규는 아예 보이지 않는다(`semantic.reg_units(strict=True)`, #016 재생 누수).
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


def new_law_cached(day: str) -> bool:
    """그날 공포분 목록·본문을 받아 뒀나 (`data/law/new/<날짜>/`).

    갈래 C는 **그날 공포된 법령 전체**(하루 0~80건)를 봐야 한다. 법제처 API는 등록 IP에서만
    응답하므로 재생에서는 받아 둔 날만 돌 수 있다. 받아 두려면:
        python -m kic_agent.sources.law_api <YYYY-MM-DD>
    """
    folder = config.LAW_DIR / 'new' / day
    return folder.is_dir() and any(folder.glob('*.json'))


def run_day(day: str, conn: sqlite3.Connection | None = None, replay: bool = True,
            save: bool = False, law_names: list[str] | None = None,
            verify_evidence: bool = False, report=None,
            flow1: bool = True, flow2: bool = True,
            new_laws: bool = True) -> list[Finding]:
    """하루치. `day` = 'YYYY-MM-DD'. replay=True 면 그 날짜 기준으로만 본다.

    두 flow를 한 번에 돈다 (모듈 docstring 참고).
      `flow1`     상위법령 변경 — 기존 법령 개정(갈래 A) + 새 법령(갈래 C)
      `flow2`     KIC 내규 변경 — 정합성 점검(갈래 B)
      `new_laws`  flow 1에서 갈래 C를 돌릴지. 그날 공포분을 받아 둔 날만 실제로 돈다

    `verify_evidence=True` 면 갈래 판정 뒤에 **[3 원문 대조 검증]**(계획서 §4.11)을 거친다.
    검증은 **판정과 같은 `day`** 를 기준으로 돈다 — 시행일(due_date)로 대조하면 그 사이에 내규
    버전이 바뀌어 **원문에 있는 근거가 없다고 나온다**(#027에서 8건이 그렇게 잘못 떨어졌다).
    """
    own = conn is None
    conn = conn or db.connect()
    try:
        findings: list[Finding] = []
        # 재실행이 쌓이지 않게 그날 저장분을 먼저 지운다 (#040).
        if save:
            _clear_day(conn, day)

        # ── flow 1a: 이미 연결된 법령이 개정됐다 ──
        if flow1:
            for change in changes.promulgated_on(day, law_names):
                if change.is_new_law:
                    # 제정은 아래 갈래 C가 맡는다. 여기서는 감지만 기록한다.
                    if save:
                        _save_event(conn, day, change, source='new_law')
                    continue
                if save:
                    _save_event(conn, day, change, source='law')
                got = a_law_change.analyze(conn, change, as_of=day)
                findings += got
                if save:
                    _save_findings(conn, day, got, change=change)

        # ── flow 1b: 새로 제정된 법령이 KIC와 관련 있나 (갈래 C) ──
        if flow1 and new_laws and new_law_cached(day):
            from .branches import c_new_law
            _, got = c_new_law.run_day(day, verbose=False)
            findings += got
            if save:
                _save_findings(conn, day, got)

        # ── flow 2: KIC 내규가 바뀌었다 -> 상위 법령과 어긋나지 않는지 ──
        if flow2:
            from .branches import b_reg_change
            for rc in changes.reg_revised_on(conn, day):
                if save:
                    _save_reg_event(conn, day, rc)
                # 바뀐 조문만 점검한다. 본문이 안 바뀐 개정(별표만 바뀐 임원보수규정 등)은
                # 연결이 있는 조문 전부를 보는 정기 점검으로 돌린다.
                got = b_reg_change.analyze(conn, rc.reg_id, rc.version, as_of=day,
                                           articles=rc.articles or None)
                findings += got
                if save:
                    _save_findings(conn, day, got)

        if verify_evidence:
            from . import verify as verify_mod
            findings = verify_mod.verify_all(conn, findings, day, report)
        return findings
    finally:
        if own:
            conn.close()


def run_range(start: str, end: str, conn: sqlite3.Connection | None = None,
              save: bool = False, law_names: list[str] | None = None,
              verbose: bool = False, verify_evidence: bool = False,
              report=None) -> list[Finding]:
    """구간을 하루씩 재생. 백테스트가 이것이다."""
    own = conn is None
    conn = conn or db.connect()
    try:
        out: list[Finding] = []
        for day in _dates(start, end):
            got = run_day(day, conn=conn, replay=True, save=save, law_names=law_names,
                          verify_evidence=verify_evidence, report=report)
            if verbose:
                detected = changes.promulgated_on(day, law_names)
                if detected or got:
                    config.say(f'[{day}] 공포 {len(detected)}건 / 판정 {len(got)}건')
                    for c in detected:
                        config.say(f'    · {c.summary()}')
                    for f in got:
                        config.say(f'    → {f.reg_id} {f.article_key} {f.verdict} '
                              f'({f.relation_type}, {f.law_name} {f.law_unit})')
            out += got
        return out
    finally:
        if own:
            conn.close()


def _clear_day(conn, day: str) -> None:
    """그날 저장분을 지운다 — **같은 날을 두 번 돌려도 쌓이지 않게** (#040).

    '매일 1회'가 전제인 시스템에서 재실행은 흔하다(수집 실패 보충, 로직 수정 후 재판정).
    그런데 저장이 단순 INSERT 라서 2021-05-18 을 세 번 돌렸더니 이벤트가 **3벌** 쌓였다.
    그 상태로 화면을 붙이면 건수가 그대로 부풀려진다.

    '그날의 판정은 이것이다'가 맞는 뜻이므로, 넣기 전에 그날 것을 지운다.
    사람이 내린 결정(`decisions`)은 건드리지 않는다 — 지워진 판정에 딸린 것만 함께 사라진다.
    """
    conn.execute('DELETE FROM decisions WHERE finding_id IN '
                 '(SELECT finding_id FROM findings WHERE detected_on = ?)', (day,))
    conn.execute('DELETE FROM findings WHERE detected_on = ?', (day,))
    conn.execute('DELETE FROM change_events WHERE detected_on = ?', (day,))
    conn.commit()


def _save_event(conn, day: str, change, source: str, *, commit=True) -> int:
    cur = conn.execute(
        'INSERT INTO change_events (detected_on, source, object_id, version_key, promulgated, '
        'effective, diff_json) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (day, source, change.law_id, change.new.mst, change.promulgated, change.effective,
         json.dumps({'summary': change.summary(),
                     'units': [{'kind': u.kind, 'label': u.label, 'tidy_only': u.tidy_only}
                               for u in change.units]}, ensure_ascii=False)))
    if commit:
        conn.commit()
    return cur.lastrowid


def _save_reg_event(conn, day: str, rc) -> int:
    """flow 2 — KIC 내규 개정을 change_events 에 남긴다."""
    cur = conn.execute(
        'INSERT INTO change_events (detected_on, source, object_id, version_key, promulgated, '
        'effective, diff_json) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (day, 'reg', rc.reg_id, rc.version, rc.revised_on, rc.revised_on,
         json.dumps({'summary': rc.summary(), 'prev_version': rc.prev_version,
                     'articles': rc.articles}, ensure_ascii=False)))
    conn.commit()
    return cur.lastrowid


def _save_findings(conn, day: str, findings: list[Finding], change=None, *, commit=True) -> None:
    """판정을 findings 표에 넣는다. `change` 가 있으면 그 change_event 에 묶는다.

    flow 2(내규 변경)와 갈래 C(새 법령)는 LawChange 가 없으므로 event_id 없이 넣는다 —
    날짜(detected_on 은 change_events 쪽)와 branch 로 구분된다.
    """
    event_id = None
    if change is not None:
        event = conn.execute(
            'SELECT event_id FROM change_events WHERE detected_on = ? AND object_id = ? '
            'AND version_key = ? ORDER BY event_id DESC LIMIT 1',
            (day, change.law_id, change.new.mst)).fetchone()
        event_id = event['event_id'] if event else None
    conn.executemany(
        'INSERT INTO findings (event_id, detected_on, reg_id, article_key, hang, verdict, '
        'relation_type, rationale, evidence_json, draft_text, due_date, confidence, branch) '
        'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
        [(event_id, day, f.reg_id, f.article_key, f.hang, f.verdict, f.relation_type, f.rationale,
          json.dumps({'law': f.evidence_law, 'reg': f.evidence_reg, 'law_unit': f.law_unit,
                      'law_name': f.law_name, 'link_method': f.link_method,
                      'synth': f.evidence_synth,
                      # 근거 경로를 **저장해 둔다** (#040). 위임 사슬의 중간 마디는 판정할
                      # 때만 알 수 있어서, 저장하지 않으면 화면에서 다시 만들 수 없다.
                      'path': [[n.label, n.kind, n.via] for n in f.path]},
                     ensure_ascii=False),
          f.draft_text, f.due_date, f.confidence, f.branch) for f in findings])
    if commit:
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
    config.say(f'\n판정 {len(found)}건')
    for verdict in ('needs_change', 'no_impact', 'needs_review'):
        rows = [f for f in found if f.verdict == verdict]
        if rows:
            config.say(f'  {verdict}: {len(rows)}건')
            for f in rows:
                config.say(f'    {f.reg_id} {f.article_key} <- {f.law_name} {f.law_unit} '
                      f'({f.relation_type}/{f.link_method}, 기한 {f.due_date})')
                config.say(f'      {f.rationale}')
