"""SQLite 연결 DB 스키마와 입출력 (계획서 §3).

목적: KIC 내규 조문 ↔ 상위 규범 조문의 연결(에이전트의 Memory)과, 감지된 변화·판정·사람 결정을 담는다.
사용: `from kic_agent.store import db` 후 `with db.connect() as conn: db.init_schema(conn)`
      스키마만 다시 만들려면  python -m kic_agent.store.db --reset
입력: 없음 (파서·수집기가 넣는다)
출력: data/kic.db

핵심 원칙: **조문의 정체성은 버전과 분리한다.**
  - 법령: `law_id(법령ID) + jo + jo_branch + hang`. MST(법령일련번호)는 버전마다 바뀌므로 정체성으로 쓰지 않는다.
  - 내규: `reg_id + article_key + hang`.
버전별 문구는 `law_units` / `reg_units`에 따로 둔다.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from .. import config

SCHEMA = """
PRAGMA foreign_keys = ON;

-- ───────── KIC 내규 ─────────
CREATE TABLE IF NOT EXISTS regulations (
    reg_id   TEXT PRIMARY KEY,          -- 폴더 이름 (vacation_rule 등)
    name     TEXT NOT NULL,             -- 규정명 (휴가세칙)
    folder   TEXT,
    field    TEXT,                      -- 분야: 인사노무/청렴/보안/자산운용/지배구조 (§4.6)
    dept     TEXT                       -- 소관부서 (#003)
);

CREATE TABLE IF NOT EXISTS reg_versions (
    reg_id       TEXT NOT NULL REFERENCES regulations(reg_id),
    version_date TEXT NOT NULL,         -- 'YYYY-MM' (파일명 기준)
    revised_on   TEXT,                  -- PDF 머리말 마지막 개정일 'YYYY-MM-DD'
    rev_no       INTEGER,               -- 개정 차수
    file         TEXT,
    PRIMARY KEY (reg_id, version_date)
);

CREATE TABLE IF NOT EXISTS reg_units (
    reg_id       TEXT NOT NULL,
    version_date TEXT NOT NULL,
    article_key  TEXT NOT NULL,         -- '제18조', '제11조의2', 별표는 '별표1'
    title        TEXT,
    hang         INTEGER NOT NULL,      -- 항 번호. ① 앞 본문과 항이 없는 조문은 0
    text         TEXT NOT NULL,
    PRIMARY KEY (reg_id, version_date, article_key, hang),
    FOREIGN KEY (reg_id, version_date) REFERENCES reg_versions(reg_id, version_date)
);

-- ───────── 상위 법령 ─────────
CREATE TABLE IF NOT EXISTS laws (
    law_id     TEXT PRIMARY KEY,        -- 법제처 법령ID (버전이 바뀌어도 같다)
    name       TEXT NOT NULL,
    short_name TEXT,                    -- 법령명약칭
    ministry   TEXT,                    -- 소관부처명
    kind       TEXT                     -- 법률/대통령령/총리령...
);

CREATE TABLE IF NOT EXISTS law_versions (
    law_id      TEXT NOT NULL REFERENCES laws(law_id),
    mst         TEXT NOT NULL,          -- 법령일련번호 (버전마다 다르다)
    effective   TEXT,                   -- 시행일자 YYYYMMDD
    promulgated TEXT,                   -- 공포일자 YYYYMMDD (감지 기준일)
    change_kind TEXT,                   -- 제정/일부개정/타법개정
    reason_text TEXT,                   -- 제개정이유 (갈래 C 1단계에 쓴다)
    PRIMARY KEY (law_id, mst)
);

CREATE TABLE IF NOT EXISTS law_units (
    law_id       TEXT NOT NULL,
    mst          TEXT NOT NULL,
    jo           INTEGER NOT NULL,      -- 조문번호
    jo_branch    INTEGER NOT NULL DEFAULT 0,   -- 조문가지번호 (제11조의2 -> 2)
    hang         INTEGER NOT NULL DEFAULT 0,
    ho           INTEGER NOT NULL DEFAULT 0,   -- 호. 0 = 호 앞의 항 본문
    jo_title     TEXT,
    text         TEXT NOT NULL,
    amend_tags   TEXT,                  -- '<개정 2024.7.2>' 등 표시 원문
    jo_key       TEXT,                  -- 법제처 조문키
    moved_from   TEXT,                  -- 조문이동이전
    moved_to     TEXT,                  -- 조문이동이후
    changed_flag TEXT,                  -- 조문변경여부
    unit_eff     TEXT,                  -- 조문시행일자
    PRIMARY KEY (law_id, mst, jo, jo_branch, hang, ho),
    FOREIGN KEY (law_id, mst) REFERENCES law_versions(law_id, mst)
);

-- 별표는 조문과 번호 체계가 달라 따로 둔다. G7(임원보수규정 별표1 <- 공무원보수규정 별표 32)에 쓴다.
CREATE TABLE IF NOT EXISTS law_annexes (
    law_id    TEXT NOT NULL,
    mst       TEXT NOT NULL,
    no        TEXT NOT NULL,            -- 별표번호 ('0032')
    branch    TEXT NOT NULL DEFAULT '', -- 별표가지번호
    kind      TEXT,                     -- 별표구분 (별표/서식 등)
    title     TEXT,
    text      TEXT,                     -- 표는 셀 단위 중첩 리스트가 JSON 문자열로
    unit_eff  TEXT,
    PRIMARY KEY (law_id, mst, no, branch)
);

-- 법령 조문 사이의 간선 (위임 사슬·인용 그래프). 계획서 §4.4 경로 ②.
-- 법제처 `lsDelegated` 가 조문별 인용을 `조항호목`까지 구조화해 준다(#009) — 우리가 뽑지 않는다.
-- 출처(src)는 조회한 법령의 조문, 대상(dst)은 그 조문이 인용·위임한 곳이다.
CREATE TABLE IF NOT EXISTS law_edges (
    edge_id     INTEGER PRIMARY KEY AUTOINCREMENT,
    src_law_id  TEXT NOT NULL,
    src_jo      INTEGER NOT NULL,
    src_hang    INTEGER,              -- 조항호목에서 읽은 항 (없으면 NULL)
    src_ho      INTEGER,
    kind        TEXT NOT NULL,        -- 인용법령 | 시행령 | 시행규칙 | 위임규정 | 자기인용
    dst_kind    TEXT NOT NULL,        -- law | regulation (정관·내부규정)
    dst_name    TEXT NOT NULL,
    dst_law_id  TEXT,                 -- 못 찾으면 NULL (받아 두지 않은 법령)
    dst_mst     TEXT,
    dst_jo      INTEGER,              -- 0/NULL = 법 전체 인용
    dst_jo_title TEXT,
    line_text   TEXT,                 -- 인용이 들어 있는 원문 줄 (근거)
    link_text   TEXT,
    fetched_on  TEXT DEFAULT (datetime('now'))
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_law_edges_uniq ON law_edges(
    src_law_id, src_jo, coalesce(src_hang, -1), coalesce(src_ho, -1),
    kind, dst_name, coalesce(dst_jo, -1), coalesce(link_text, ''));
CREATE INDEX IF NOT EXISTS idx_law_edges_dst ON law_edges(dst_law_id, dst_jo);
CREATE INDEX IF NOT EXISTS idx_law_edges_src ON law_edges(src_law_id, src_jo);

-- ───────── 연결 DB (Memory) ─────────
CREATE TABLE IF NOT EXISTS links (
    link_id       INTEGER PRIMARY KEY AUTOINCREMENT,
    reg_id        TEXT NOT NULL,
    article_key   TEXT NOT NULL,
    hang          INTEGER NOT NULL DEFAULT 0,
    law_id        TEXT,                 -- 아직 못 찾은 법령은 NULL, 이름은 law_name 에
    target_reg_id TEXT,                 -- 내규 -> 내규 연결의 대상 reg_id (PDF가 없으면 NULL)
    law_name      TEXT NOT NULL,        -- 인용된 그대로의 법령명/내규명
    jo            INTEGER,              -- 조문 지정이 없는 인용(법 전체)은 NULL
    jo_branch     INTEGER DEFAULT 0,
    hang_law      INTEGER,
    ho_law        INTEGER,              -- 호
    mok_law       TEXT,                 -- 목 ('아')
    law_annex_no  TEXT,                 -- 조문이 아니라 별표를 가리키는 연결 ('0032')
    item_map      TEXT,                 -- 수치 연동에서 맞대는 항목 {"사장": "차관"} (JSON)
    target_kind   TEXT NOT NULL,        -- 'law' | 'regulation' (내규↔내규)
    relation_type TEXT NOT NULL,        -- direct_ref | wording | benchmark | numeric
    method        TEXT NOT NULL,        -- explicit | delegation | semantic | manual
    status        TEXT NOT NULL,        -- auto_confirmed | candidate | confirmed | rejected
    evidence_reg  TEXT,                 -- KIC 원문의 인용 문장 (원문 대조 검증용)
    evidence_law  TEXT,
    confidence    REAL,
    note          TEXT,
    created_at    TEXT DEFAULT (datetime('now')),
    confirmed_by  TEXT
);

-- 같은 연결을 두 번 넣지 않기 위한 유일 색인.
-- 컬럼 UNIQUE 로는 안 된다: SQLite 는 UNIQUE 안의 NULL 을 서로 다른 값으로 보기 때문에
-- 조문 지정이 없는 인용(jo 가 NULL)이 돌릴 때마다 쌓였다(#011에서 62건 -> 124건).
CREATE UNIQUE INDEX IF NOT EXISTS idx_links_uniq ON links(
    reg_id, article_key, hang, law_name, method,
    coalesce(jo, -1), coalesce(jo_branch, 0),
    coalesce(hang_law, -1), coalesce(ho_law, -1), coalesce(mok_law, ''),
    coalesce(law_annex_no, ''));

CREATE INDEX IF NOT EXISTS idx_links_law ON links(law_id, jo, jo_branch);
CREATE INDEX IF NOT EXISTS idx_links_reg ON links(reg_id, article_key);
CREATE INDEX IF NOT EXISTS idx_links_name ON links(law_name);

-- ───────── 변화·판정·결정 ─────────
CREATE TABLE IF NOT EXISTS change_events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    detected_on TEXT NOT NULL,          -- 재생에서는 그 날짜
    source      TEXT NOT NULL,          -- law | reg | new_law | overseas
    object_id   TEXT NOT NULL,          -- law_id 또는 reg_id
    version_key TEXT,                   -- mst 또는 version_date
    promulgated TEXT,
    effective   TEXT,
    diff_json   TEXT
);

CREATE TABLE IF NOT EXISTS findings (
    finding_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id      INTEGER REFERENCES change_events(event_id),
    -- **그 판정을 어느 날 내렸나.** event_id 로는 알 수 없다 — flow 2(내규 변경)와 갈래 C
    -- (새 법령)는 LawChange 가 없어 event_id 가 NULL 이기 때문이다(#040).
    -- 이 열이 없으면 '그날 것만 지우고 다시 넣기'가 안 되어, 같은 날을 두 번 돌리면 쌓인다.
    detected_on   TEXT,
    reg_id        TEXT,
    article_key   TEXT,
    hang          INTEGER DEFAULT 0,
    verdict       TEXT NOT NULL,        -- needs_change | no_impact | needs_review
                                        -- | new_article_needed | standard_gap
    relation_type TEXT,
    rationale     TEXT,
    evidence_json TEXT,
    draft_text    TEXT,                 -- 수정안 초안
    due_date      TEXT,                 -- 시행일
    confidence    REAL,
    branch        TEXT                  -- A | B | C
);

CREATE TABLE IF NOT EXISTS decisions (
    finding_id INTEGER PRIMARY KEY REFERENCES findings(finding_id),
    decided_on TEXT NOT NULL,
    decision   TEXT NOT NULL,           -- accept | reject | edit
    note       TEXT
);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path) if path else config.DB_PATH
    if path != Path(':memory:'):
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys = ON')
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def load_regulations(conn: sqlite3.Connection) -> None:
    """config.REGULATIONS 를 regulations 표에 넣는다."""
    conn.executemany(
        'INSERT OR REPLACE INTO regulations (reg_id, name, folder, field) VALUES (?, ?, ?, ?)',
        [(k, v['name'], k, v['field']) for k, v in config.REGULATIONS.items()])
    conn.commit()


def add_link(conn: sqlite3.Connection, **row) -> int | None:
    """links 한 줄. 같은 연결이 이미 있으면 건너뛴다(UNIQUE). 돌려주는 값은 link_id 또는 None."""
    cols = ('reg_id', 'article_key', 'hang', 'law_id', 'target_reg_id', 'law_name', 'jo',
            'jo_branch', 'hang_law', 'ho_law', 'mok_law', 'law_annex_no', 'item_map',
            'target_kind', 'relation_type', 'method', 'status', 'evidence_reg',
            'evidence_law', 'confidence', 'note')
    values = [row.get(c) for c in cols]
    cur = conn.execute(
        f'INSERT OR IGNORE INTO links ({", ".join(cols)}) VALUES ({", ".join("?" * len(cols))})',
        values)
    return cur.lastrowid if cur.rowcount else None


def counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = ('regulations', 'reg_versions', 'reg_units', 'laws', 'law_versions',
              'law_units', 'law_annexes', 'law_edges', 'links', 'change_events',
              'findings', 'decisions')
    return {t: conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in tables}


if __name__ == '__main__':
    if '--reset' in sys.argv and config.DB_PATH.exists():
        config.DB_PATH.unlink()
        config.say(f'지웠다: {config.DB_PATH}')
    with connect() as c:
        init_schema(c)
        load_regulations(c)
        config.say(f'{config.DB_PATH} 준비 완료: {counts(c)}')
