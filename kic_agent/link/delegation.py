"""위임 사슬 — 법령 조문 사이의 간선과 그래프 전파 (계획서 §4.4 경로 ②).

목적: KIC 내규가 법률만 인용하고 실제 기준은 그 법률이 위임한 시행령에 있는 경우, 직접 연결로는
     시행령 개정이 안 잡힌다. 간선을 두면 '시행령 조문 변경 → 모법 조문 → 그 모법 조문을 인용한
     KIC 조문'으로 2홉 전파할 수 있다.
사용: `from kic_agent.link import delegation`
      python -m kic_agent.link.delegation            간선 적재 (받아 둔 법령 전부)
      python -m kic_agent.link.delegation --report   전파로 새로 잡히는 KIC 조문 측정
입력: 법제처 `lsDelegated` (sources.law_api.delegated), data/kic.db 의 laws·law_versions·links
출력: `law_edges` 표, `propagate()` 전파 결과

**간선을 우리가 뽑지 않는다.** 법제처가 조문별 인용을 `조항호목`까지 구조화해 준다(#009).
Graph RAG 식으로 LLM에게 엔티티·관계를 추출시킬 필요가 없다는 판단의 근거가 이것이다(#017).
"""
from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from .. import config
from ..sources import law_api
from ..store import db
from . import explicit

# '제10조제2항제1호' -> (10, 2, 1)
JOHANGHO = re.compile(r'제\s*(\d+)\s*조(?:\s*의\s*(\d+))?(?:\s*제\s*(\d+)\s*항)?(?:\s*제\s*(\d+)\s*호)?')
KINDS_LAW = ('인용법령', '시행령', '시행규칙')


@dataclass
class LawEdge:
    src_law_id: str
    src_jo: int
    src_hang: int | None
    src_ho: int | None
    kind: str
    dst_kind: str
    dst_name: str
    dst_law_id: str | None
    dst_mst: str | None
    dst_jo: int | None
    dst_jo_title: str
    line_text: str
    link_text: str


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _pick(values: list, i: int):
    """참조 i번째에 해당하는 값. 리스트가 짧으면 첫 값을 쓴다(단일 값이 통째로 온 경우)."""
    if not values:
        return ''
    return values[i] if i < len(values) else values[0]


def parse_edges(data: dict, src_law_id: str, src_law_name: str,
                mst_to_law_id: dict[str, str] | None = None) -> list[LawEdge]:
    """lsDelegated 응답 -> 간선 목록."""
    mst_to_law_id = mst_to_law_id or {}
    law = (data.get('lsDelegated') or {}).get('법령') or {}
    out: list[LawEdge] = []
    for item in _as_list(law.get('위임조문정보')):
        src_info = item.get('조정보') or {}
        src_jo_default = int(re.match(r'\d+', str(src_info.get('조문번호') or '0')).group(0))
        for info in _as_list(item.get('위임정보')):
            kinds = _as_list(info.get('위임구분'))
            is_reg = '위임규정조문정보' in info
            refs = _as_list(info.get('위임규정조문정보') if is_reg else info.get('위임법령조문정보'))
            # 참조가 여러 개면 제목·일련번호·위임구분도 같은 길이의 리스트로 온다 (#018).
            names = _as_list(info.get('위임규정제목') if is_reg else info.get('위임법령제목'))
            msts = _as_list(info.get('위임규정일련번호') if is_reg
                            else info.get('위임법령일련번호'))
            for i, ref in enumerate(refs):
                kind = str(_pick(kinds, i) or '인용법령')
                name = str(ref.get('위임규정제목') or _pick(names, i) or '')
                dst_mst = str(_pick(msts, i) or '') or None
                if not name:
                    name, kind = src_law_name, '자기인용'
                spec = JOHANGHO.match(str(ref.get('조항호목') or ''))
                src_jo = int(spec.group(1)) if spec else src_jo_default
                src_hang = int(spec.group(3)) if spec and spec.group(3) else None
                src_ho = int(spec.group(4)) if spec and spec.group(4) else None
                dst_jo_raw = str(ref.get('위임법령조문번호') or '0')
                dst_jo = int(dst_jo_raw) if dst_jo_raw.isdigit() and dst_jo_raw != '0' else None
                canon = explicit.canonical_law(name)
                out.append(LawEdge(
                    src_law_id=src_law_id, src_jo=src_jo, src_hang=src_hang, src_ho=src_ho,
                    kind=kind or '인용법령',
                    dst_kind='regulation' if is_reg else 'law',
                    dst_name=canon or name,
                    dst_law_id=(explicit.law_id_of(canon) if canon else None)
                    or mst_to_law_id.get(dst_mst or ''),
                    dst_mst=dst_mst, dst_jo=dst_jo,
                    dst_jo_title=str(ref.get('위임법령조문제목') or ''),
                    line_text=str(ref.get('라인텍스트') or '')[:400],
                    link_text=str(ref.get('링크텍스트') or '')[:120]))
    return out


# ---------- 적재 ----------

def load_edges(conn: sqlite3.Connection, verbose: bool = True) -> int:
    """받아 둔 법령마다 lsDelegated 를 받아 간선을 넣는다. 법령 하나당 API 1회."""
    mst_to_law_id = {row['mst']: row['law_id']
                     for row in conn.execute('SELECT law_id, mst FROM law_versions')}
    laws = conn.execute(
        'SELECT l.law_id, l.name, max(v.mst) AS mst FROM laws l '
        'JOIN law_versions v ON v.law_id = l.law_id GROUP BY l.law_id ORDER BY l.name'
    ).fetchall()
    total, failed = 0, []
    for row in laws:
        try:
            data = law_api.delegated(row['mst'], row['law_id'])
        except law_api.AuthError:
            raise
        except Exception as e:                       # noqa: BLE001
            # 법령 하나가 HTTP 500 을 내도 나머지는 받는다 (#018: 민법에서 발생)
            failed.append(f'{row["name"]}: {type(e).__name__}')
            continue
        if not data:
            continue
        edges = parse_edges(data, row['law_id'], row['name'], mst_to_law_id)
        added = 0
        for e in edges:
            cur = conn.execute(
                'INSERT OR IGNORE INTO law_edges (src_law_id, src_jo, src_hang, src_ho, kind, '
                'dst_kind, dst_name, dst_law_id, dst_mst, dst_jo, dst_jo_title, line_text, '
                'link_text) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                (e.src_law_id, e.src_jo, e.src_hang, e.src_ho, e.kind, e.dst_kind, e.dst_name,
                 e.dst_law_id, e.dst_mst, e.dst_jo, e.dst_jo_title, e.line_text, e.link_text))
            added += cur.rowcount
        total += added
        if verbose and edges:
            kinds = {}
            for e in edges:
                kinds[e.kind] = kinds.get(e.kind, 0) + 1
            config.say(f'  {row["name"]:34s} 간선 {len(edges):4d}개 (새로 {added:4d}) {kinds}')
    conn.commit()
    if verbose and failed:
        config.say(f'  받지 못한 법령 {len(failed)}개: {", ".join(failed)}')
    return total


# ---------- 그래프 전파 ----------

@dataclass
class Hop:
    """전파 경로 한 칸. 브리핑에 근거 경로로 그대로 쓴다."""
    law_id: str
    law_name: str
    jo: int
    via_kind: str
    line_text: str


# 전파에 쓸 간선 종류.
#
# **'인용법령'은 전파하지 않는다.** 처음엔 모든 간선을 따라갔는데 뜻이 안 맞는 경로가 나왔다(#018):
#   공무원보수규정 변경 → 국가공무원법 제47조(이 조문이 보수규정에 위임) → 공직자의 이해충돌
#   방지법 제2조(공직자 정의에서 국가공무원법을 인용)
# 뒤 칸이 틀렸다. 이해충돌방지법이 국가공무원법을 '인용'한다고 해서, 국가공무원법이 위임한
# 하위 시행령이 바뀐 것이 이해충돌방지법 제2조의 뜻을 바꾸지는 않는다.
# 전파가 성립하는 것은 **위임 방향**뿐이다: 모법 조문이 하위 법령에 위임했고, 그 하위 법령이
# 바뀌면 모법 조문을 인용한 KIC 내규가 영향받는다.
DELEGATION_KINDS = ('시행령', '시행규칙', '위임규정')


def citing_units(conn: sqlite3.Connection, law_id: str, jo: int | None,
                 kinds: tuple[str, ...] = DELEGATION_KINDS) -> list[sqlite3.Row]:
    """그 조문에 **위임한** 모법 조문들 (간선을 거꾸로 따라간다).

    `dst_jo` 가 NULL 인 간선(하위 법령 전체에 위임)도 포함한다.
    자기 자신으로 가는 간선(같은 법 같은 조문)은 뺀다 — 1홉짜리 헛경로가 됐다(#018).
    """
    marks = ', '.join('?' * len(kinds))
    return conn.execute(
        f'SELECT e.*, l.name AS src_name FROM law_edges e '
        f'LEFT JOIN laws l ON l.law_id = e.src_law_id '
        f'WHERE e.dst_law_id = ? AND (e.dst_jo IS NULL OR e.dst_jo = ?) '
        f'AND e.kind IN ({marks}) '
        f'AND NOT (e.src_law_id = e.dst_law_id AND e.src_jo = e.dst_jo)',
        (law_id, jo, *kinds)).fetchall()


def propagate(conn: sqlite3.Connection, law_id: str, jo: int | None, hops: int = 2,
              kinds: tuple[str, ...] = DELEGATION_KINDS
              ) -> list[tuple[str, int, list[Hop]]]:
    """`(law_id, jo)` 가 바뀌었을 때 위임 간선을 거꾸로 따라가 닿는 법령 조문들.

    돌려주는 것: [(도달한 law_id, 도달한 jo, 거쳐 온 경로)]. 출발점은 넣지 않는다.
    `hops=2` 는 법 → 시행령 → 시행규칙 사슬까지 본다는 뜻이다.
    """
    seen = {(law_id, jo)}
    frontier = [(law_id, jo, [])]
    out: list[tuple[str, int, list[Hop]]] = []
    for _ in range(hops):
        nxt = []
        for cur_law, cur_jo, path in frontier:
            for edge in citing_units(conn, cur_law, cur_jo, kinds):
                key = (edge['src_law_id'], edge['src_jo'])
                if key in seen:
                    continue
                seen.add(key)
                step = Hop(law_id=edge['src_law_id'], law_name=edge['src_name'] or '',
                           jo=edge['src_jo'], via_kind=edge['kind'],
                           line_text=edge['line_text'] or '')
                route = path + [step]
                out.append((edge['src_law_id'], edge['src_jo'], route))
                nxt.append((edge['src_law_id'], edge['src_jo'], route))
        frontier = nxt
        if not frontier:
            break
    return out


def affected_kic(conn: sqlite3.Connection, law_id: str, jo: int | None,
                 hops: int = 2) -> list[dict]:
    """간선을 따라가 닿는 법령 조문을 인용하는 KIC 조문들 (간접 영향).

    직접 연결(links 에 그 법령 조문이 바로 걸린 것)은 갈래 A가 이미 본다. 여기서는
    **간접만** 돌려준다 — 그래프가 실제로 무엇을 더 잡는지 재려면 그렇게 나눠야 한다.
    """
    direct = {(r['reg_id'], r['article_key']) for r in conn.execute(
        'SELECT reg_id, article_key FROM links WHERE law_id = ? AND status != ? '
        'AND (jo IS NULL OR jo = ?)', (law_id, 'rejected', jo))}
    best: dict[tuple, dict] = {}
    for reached_law, reached_jo, route in propagate(conn, law_id, jo, hops):
        rows = conn.execute(
            'SELECT reg_id, article_key, hang, relation_type, method, status, law_name '
            'FROM links WHERE law_id = ? AND jo = ? AND status != ?',
            (reached_law, reached_jo, 'rejected')).fetchall()
        for row in rows:
            if (row['reg_id'], row['article_key']) in direct:
                continue
            key = (row['reg_id'], row['article_key'], reached_law, reached_jo)
            if key in best and best[key]['hops'] <= len(route):
                continue                     # 같은 결론에 더 짧은 경로가 이미 있다
            best[key] = {'reg_id': row['reg_id'], 'article_key': row['article_key'],
                         'hang': row['hang'], 'relation_type': row['relation_type'],
                         'method': row['method'], 'via_law': row['law_name'],
                         'via_jo': reached_jo, 'hops': len(route),
                         'path': ' → '.join(f'{h.law_name} 제{h.jo}조({h.via_kind})'
                                            for h in route),
                         # 그림으로 그리려면 합쳐진 문자열이 아니라 홉 하나하나가 필요하다(#035).
                         # **마지막 홉이 곧 via 노드다** — KIC가 인용하는 그 조문이다.
                         'route': [{'law_name': h.law_name, 'jo': h.jo,
                                    'via_kind': h.via_kind} for h in route]}
    return sorted(best.values(), key=lambda g: (g['hops'], g['reg_id'], g['article_key']))


# ---------- 측정 ----------

def report(conn: sqlite3.Connection) -> None:
    """간선 통계와, 전파로 **새로 잡히는** KIC 조문 수를 센다."""
    total = conn.execute('SELECT count(*) FROM law_edges').fetchone()[0]
    config.say(f'law_edges {total}개')
    config.say('  위임구분별: ' + ', '.join(
        f'{r[0]}={r[1]}' for r in conn.execute(
            'SELECT kind, count(*) FROM law_edges GROUP BY 1 ORDER BY 2 DESC')))
    config.say('  대상 종류별: ' + ', '.join(
        f'{r[0]}={r[1]}' for r in conn.execute(
            'SELECT dst_kind, count(*) FROM law_edges GROUP BY 1')))
    resolved = conn.execute(
        'SELECT sum(dst_law_id IS NOT NULL), count(*) FROM law_edges').fetchone()
    config.say(f'  대상 법령ID 해결: {resolved[0]}/{resolved[1]}')

    # 위임을 받은 하위 법령 조문이 바뀌면 어느 KIC 조문이 간접으로 영향받나.
    # 출발점은 '연결 DB가 가리키는 법령 조문에 위임한 모법 조문'이 아니라, 거꾸로
    # **하위 법령 쪽**이어야 한다. 그래서 연결 DB의 조문마다 그 조문이 위임한 하위 조문을
    # 찾고, 그 하위 조문이 바뀐 상황을 가정해 전파를 돌린다.
    targets = conn.execute(
        'SELECT DISTINCT law_id, jo FROM links WHERE law_id IS NOT NULL AND jo IS NOT NULL'
    ).fetchall()
    downstream = conn.execute(
        f'SELECT DISTINCT e.dst_law_id, e.dst_jo FROM law_edges e JOIN links k '
        f'  ON k.law_id = e.src_law_id AND k.jo = e.src_jo '
        f'WHERE e.kind IN ({", ".join("?" * len(DELEGATION_KINDS))}) '
        f'  AND e.dst_law_id IS NOT NULL AND e.dst_jo IS NOT NULL '
        f'  AND NOT (e.src_law_id = e.dst_law_id AND e.src_jo = e.dst_jo)',
        DELEGATION_KINDS).fetchall()
    config.say(f'\n연결 DB의 법령 조문 {len(targets)}개가 위임한 하위 법령 조문: {len(downstream)}개')
    rows, articles = [], set()
    for row in downstream:
        got = affected_kic(conn, row['dst_law_id'], row['dst_jo'])
        rows += got
        articles |= {(g['reg_id'], g['article_key']) for g in got}
    config.say(f'그 하위 조문이 바뀔 때 간접 영향 경로 {len(rows)}건 '
          f'-> 서로 다른 KIC 조문 {len(articles)}개')
    for g in rows[:10]:
        config.say(f'  {g["reg_id"]} {g["article_key"]} <- {g["via_law"]} 제{g["via_jo"]}조 '
              f'({g["hops"]}홉: {g["path"]})')


if __name__ == '__main__':
    import sys
    with db.connect() as conn:
        db.init_schema(conn)
        if '--report' not in sys.argv:
            config.say('■ 위임 간선 적재 (법령 하나당 API 1회)')
            n = load_edges(conn)
            config.say(f'새로 {n}개 추가')
        report(conn)
