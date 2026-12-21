#!/usr/bin/env python3
"""운영 화면(web/app.html)에 **실제 DB 값을 넣어** site/app/ 으로 낸다 (#040, T3 후속).

목적: `web/app.html` 은 손으로 적은 상수로 돌아가는 목업이다. 그 상수를 `data/kic.db` 와
      `analysis/briefings/*.md` 에서 뽑은 값으로 바꿔 **같은 화면이 진짜 데이터로** 돌게 한다.
사용: python scripts/build_app.py
입력: data/kic.db (change_events·findings·links·laws·regulations), analysis/briefings/*.md,
      web/app.html (화면)
출력: site/app/index.html — `window.KIC_DATA` 한 덩어리가 앞에 박힌 같은 화면

**왜 fetch 가 아니라 박아 넣나.**
  ① 데모 사이트의 불변식이 '외부 요청 0건'이다(#034). 같은 출처 fetch 는 외부는 아니지만,
  ② `web/app.html` 은 **파일을 더블클릭해서 열 수 있어야 한다**(팀 공유 방식). `file://` 에서는
     fetch 가 CORS 로 막힌다. 그래서 빌드 때 `<script>` 로 박는다.

화면은 `window.KIC_DATA` 가 있으면 그것을 쓰고, 없으면 파일 안 상수로 돌아간다. 그래서
`web/app.html` 자체는 아무것도 없이도 그대로 열린다.

**값을 지어내지 않는다.** DB에 없는 것(사람의 결정 기록 등)은 빈 채로 두고 화면이 '아직 없음'을
말하게 한다 — 심사에서 가장 먼저 깨지는 자리가 '그럴듯한 가짜 숫자'다.
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from kic_agent import config  # noqa: E402
from kic_agent.branches.a_law_change import RELATION_KO, review_draft  # noqa: E402
from kic_agent.store import db  # noqa: E402

OUT = ROOT / 'site' / 'app' / 'index.html'
APP = ROOT / 'web' / 'app.html'

VERDICT_KO = {'needs_change': '수정 필요', 'new_article_needed': '신설 필요',
              'standard_gap': '기준 차이', 'no_impact': '영향 없음',
              'needs_review': '검토 필요'}
FLOW_KO = {'A': 'flow 1 (상위법령 개정)', 'C': 'flow 1 (새 법령 제정)', 'B': 'flow 2 (내규 정합성)'}
ACTION = ('needs_change', 'new_article_needed', 'standard_gap')


def counts(conn) -> dict:
    def n(sql, *a):
        return conn.execute(sql, a).fetchone()[0]
    return {
        'laws': n('SELECT COUNT(*) FROM laws'),
        'law_versions': n('SELECT COUNT(*) FROM law_versions'),
        'law_units': n('SELECT COUNT(*) FROM law_units'),
        'law_edges': n('SELECT COUNT(*) FROM law_edges'),
        'links': n('SELECT COUNT(*) FROM links'),
        'links_auto': n("SELECT COUNT(*) FROM links WHERE status='auto_confirmed'"),
        'links_cand': n("SELECT COUNT(*) FROM links WHERE status='candidate'"),
        'regs': n('SELECT COUNT(*) FROM regulations'),
        'reg_versions': n('SELECT COUNT(*) FROM reg_versions'),
        'events': n('SELECT COUNT(*) FROM change_events'),
        'findings': n('SELECT COUNT(*) FROM findings'),
        'decisions': n('SELECT COUNT(*) FROM decisions'),
    }


def reg_name(conn, reg_id: str) -> str:
    r = conn.execute('SELECT name FROM regulations WHERE reg_id = ?', (reg_id,)).fetchone()
    return r['name'] if r else (reg_id or '')


def _impact(conn, f, names: dict) -> dict:
    """findings 한 줄 -> 화면의 '영향받은 내규 조문' 한 덩어리."""
    ev = json.loads(f['evidence_json'] or '{}')
    law_name, law_unit = ev.get('law_name', ''), ev.get('law_unit', '')
    rel = RELATION_KO.get(f['relation_type'], f['relation_type'] or '')
    rule = names.get(f['reg_id'], f['reg_id'] or '')

    # 경로: 판정이 담아 둔 것이 있으면 그대로(위임 사슬의 중간 마디가 들어 있다),
    # 없으면 두 마디로 만든다. brief.path_of() 와 같은 규칙이다.
    saved = ev.get('path') or []
    if saved:
        chain = [saved[0][0]]
        for label, _kind, via in saved[1:]:
            chain += [via, label]
    elif f['reg_id']:
        chain = [f'{law_name} {law_unit}'.strip(), rel, f'{rule} {f["article_key"]}'.strip()]
    else:
        chain = [f'{law_name} {law_unit}'.strip(), rel, '대응 내규 없음']

    law_q = ev.get('law') or []
    # 재생해도 변하지 않는 키. 사람의 결정은 여기에 매단다 (#042).
    import hashlib
    raw = '|'.join((f['branch'] or '', f['reg_id'] or '', f['article_key'] or '',
                    str(f['hang'] or 0), law_name, law_unit, f['relation_type'] or ''))
    return {
        'key': hashlib.sha1(raw.encode('utf-8')).hexdigest()[:16],
        'verdict': VERDICT_KO.get(f['verdict'], f['verdict']),
        'rule': rule or '대응 내규 없음', 'art': f['article_key'] or '',
        'ver': '', 'rel': rel, 'path': ev.get('link_method', ''),
        'conf': round(f['confidence'] or 0, 2), 'due': f['due_date'] or '',
        'chain': chain, 'reason': f['rationale'] or '',
        'only_law': [], 'only_kic': [],
        # 갈래 A의 `_judge` 는 근거를 [구 문구, 신 문구] 둘로 넣는다 -> 신구 대조로 보인다
        'old': law_q[0] if len(law_q) == 2 else '',
        'new': law_q[1] if len(law_q) == 2 else (law_q[0] if len(law_q) == 1 else ''),
        'kic': (ev.get('reg') or [''])[0],
        'synth': bool(ev.get('synth')),
        'draft': f['draft_text'] or '',
    }


def follow_up(conn, finding, event):
    """Report later versions separately. Never overwrite a reviewer's decision."""
    if finding['verdict'] not in ACTION or not finding['article_key']:
        return None
    if finding['reg_id']=='exec_pay_rule' and finding['article_key']=='별표1':
        import csv
        path = ROOT / 'analysis' / 'pay_link.csv'
        match = re.search(r'사장: .*?→ 약 ([0-9,]+)', finding['draft_text'] or '')
        if path.exists() and match:
            year = str(event['effective'])[:4]
            with path.open(encoding='utf-8-sig') as fp:
                row = next((v for v in csv.DictReader(fp) if v['year']==year), None)
            version = conn.execute("SELECT revised_on FROM reg_versions WHERE reg_id=? "
                                   "AND revised_on>? AND substr(revised_on,1,4)=? "
                                   "ORDER BY revised_on LIMIT 1",
                                   (finding['reg_id'],event['detected_on'],year)).fetchone()
            if row and version and row['kic_ceo_annual_k'].isdigit():
                proposed = int(match[1].replace(',', ''))
                actual = int(row['kic_ceo_annual_k'])
                return {'day':version[0],'status':'연간 보수 일치 후보' if actual==proposed
                        else '연간 보수와 추정액 차이 · 산식 확인',
                        'current':f'{year}년 사장 보수 {actual:,}천 원 · 단순 연동 추정 {proposed:,}천 원 '
                                  f'· 차이 {actual-proposed:+,}천 원 (연도별 비교 자료, 의결 여부 별도 확인)'}
    rows = conn.execute("""
        SELECT v.revised_on,u.hang,u.text FROM reg_versions v
        JOIN reg_units u ON u.reg_id=v.reg_id AND u.version_date=v.version_date
        WHERE v.reg_id=? AND u.article_key=? AND v.revised_on IS NOT NULL
        ORDER BY v.revised_on,u.hang
    """, (finding['reg_id'],finding['article_key']))
    versions = {}
    for day, _, text in rows:
        versions[day] = versions.get(day,'') + text
    before = [s for d,s in versions.items() if d <= event['detected_on']]
    later = [(d,s) for d,s in versions.items() if d > event['detected_on']]
    if not later or not before:
        return {'status':'후속 조문 대조 자료 부족'}
    compact = lambda s: re.sub(r'\s+', '', s)
    old = compact(before[-1])
    day, current = later[-1]
    status = '후속 조문 동일' if old == compact(current) else '후속 변경 · 반영 여부 검토'
    evidence = json.loads(finding['evidence_json'] or '{}')
    law = compact((evidence.get('law') or [''])[-1])
    # Check only the matching benefits clause, never unrelated check-up intervals.
    if '모성보호시간' in old and '모성보호시간' in law and '승인해야한다' in law:
        def covered(text):
            return any(all(token in clause for token in
                       ('모성보호시간','12주이내또는32주이후','신청'))
                       and re.search('승인(해야|하여야)한다', clause)
                       for clause in re.split('[①-⑳]', compact(text)))
        if covered(current) and not covered(old):
            status = '승인 조건 반영 후보 · 담당자 확인 필요'
    elif len(law)>25 and law in compact(current) and law not in old:
        status = '변경 문구 반영 후보 · 담당자 확인 필요'
    return {'status':status,'day':day,'current':current}


def law_relation(conn, lid, findings):
    methods = {json.loads(f['evidence_json'] or '{}').get('link_method') for f in findings}
    if 'delegation' in methods:
        return '위임 경로'
    links = conn.execute("SELECT relation_type,status FROM links WHERE law_id=? AND status!='rejected'", (lid,)).fetchall()
    confirmed = {r[0] for r in links if r[1] in ('auto_confirmed','confirmed')}
    if 'direct_ref' in confirmed: return '직접 인용'
    if 'benchmark' in confirmed: return '준용·참고'
    return '관련 후보' if links or findings else '연결 미확인'


def build_laws(conn, names: dict) -> list[dict]:
    """change_events + findings -> 화면의 '법률 변경' 목록. 최근 것부터."""
    out = []
    state = ROOT/'analysis/watch.json'
    watch = json.loads(state.read_text()) if state.exists() else {}
    rows = conn.execute(
        "SELECT * FROM change_events WHERE source IN ('law','new_law') "
        'ORDER BY detected_on DESC, event_id DESC').fetchall()
    for e in rows:
        law = conn.execute('SELECT name, ministry FROM laws WHERE law_id = ?',
                           (e['object_id'],)).fetchone()
        ver = conn.execute('SELECT change_kind FROM law_versions WHERE mst = ?',
                           (e['version_key'],)).fetchone()
        diff = json.loads(e['diff_json'] or '{}')
        fs = conn.execute('SELECT * FROM findings WHERE event_id = ?', (e['event_id'],)).fetchall()
        if e['source'] == 'new_law':
            # 갈래 C 판정은 event_id 없이 들어간다 -> 같은 날 branch='C' 로 묶는다
            fs = conn.execute("SELECT * FROM findings WHERE detected_on = ? AND branch = 'C'",
                              (e['detected_on'],)).fetchall()
        imps = [_impact(conn, f, names) for f in fs]
        for item, finding in zip(imps, fs):
            item['later'] = follow_up(conn, finding, e)
        priority = ['신설 필요', '수정 필요', '기준 차이', '검토 필요', '영향 없음']
        imps.sort(key=lambda i: priority.index(i['verdict']) if i['verdict'] in priority else 3)
        for i in imps:
            if re.search(r'\b[a-z]+: .*→', i['draft']):
                i['draft'] = review_draft(i['kic'], i['new'], i['art'])
                i['reason'] = i['reason'].split('법령에만 있는')[0] + ' 적용 조건과 의무 수준을 확인하세요.'
        acts = [i for i in imps if i['verdict'] in ('수정 필요', '신설 필요', '기준 차이')]
        summary = diff.get('summary', '')
        out.append({
            'id': f"E{e['event_id']}", 'name': law['name'] if law else e['object_id'],
            'ministry': law['ministry'] if law else '', 'mst': e['version_key'] or '',
            'no': '', 'promul': _d(e['promulgated']), 'effect': _d(e['effective']),
            'type': (ver['change_kind'] if ver else '') or ('제정' if e['source'] == 'new_law' else ''),
            'summary': re.sub(r'^.*?:\s*', '', summary) if ':' in summary else summary,
            'stat': summary.split(': ')[-1] if ': ' in summary else '',
            'relation': law_relation(conn, e['object_id'], fs),
            'analysis': '영향 있음' if acts else ('영향 없음' if imps and all(i['verdict']=='영향 없음' for i in imps) else ('확인 필요' if imps else ('조문 미검출' if watch.get('since','9999') <= e['detected_on'] <= watch.get('checked','') and e['source']=='law' else '판정 기록 없음'))),
            'review': '검토 필요' if acts else ('확인 필요' if any(i['verdict']!='영향 없음' for i in imps) else '검토 기록 없음'),
            'flow': FLOW_KO.get(fs[0]['branch'] if fs else 'A', 'flow 1'),
            'detected': e['detected_on'], 'impacts': imps,
            'ai': _ai(imps), 'comments': [],
        })
    return out


def _ai(imps: list[dict]) -> dict | None:
    """수정안 초안이 있는 첫 지적을 'AI 내규 수정안' 칸에 쓴다."""
    for i in imps:
        if i.get('draft'):
            return {'target': f"{i['rule']} {i['art']}".strip(), 'basis': i['rel'],
                    'vals': [], 'draft': i['draft'],
                    'note': '초안이다. 채택과 문안 확정은 사람이 한다.'}
    return None


def _d(s: str | None) -> str:
    s = (s or '').strip()
    return f'{s[:4]}-{s[4:6]}-{s[6:8]}' if len(s) == 8 and s.isdigit() else s


def build_brief(conn) -> dict:
    """analysis/briefings/*.md 요약표 -> 브리핑 목록. 조치가 있는 날만 싣는다."""
    days, tot = [], {'days': 0, 'det': 0, 'act': 0, 'none': 0, 'rev': 0}
    for p in sorted(config.BRIEFINGS.glob('*.md'), reverse=True):
        t = p.read_text(encoding='utf-8')
        m = re.search(r'\| (\d+) \| \*\*(\d+)\*\* \| (\d+) \| (\d+) \|', t)
        if not m:
            continue
        det, act, none, rev = (int(m.group(i)) for i in (1, 2, 3, 4))
        tot['days'] += 1
        tot['det'] += det; tot['act'] += act; tot['none'] += none; tot['rev'] += rev
        if not act:
            continue
        heads = re.findall(r'^### \d+\. (.+?) — \*\*(.+?)\*\*$', t, re.M)
        flows = set(re.findall(r'- 경로: flow (\d)', t))
        days.append({'d': p.stem, 'f': 2 if flows == {'2'} else 1,
                     'det': det, 'act': act, 'none': none, 'rev': rev,
                     'new': 1 if '제정)' in t else 0,
                     'h': ' / '.join(h for h, _ in heads[:2])})
    tot['act_days'] = len(days)
    return {'tot': tot, 'days': days}


# 지도에서 색을 나누는 묶음. 화면의 범례(GCAP)와 같은 다섯 갈래다.
GROUPS = (
    ('base', ('한국투자공사',)),
    ('fin', ('자본시장', '금융')),
    ('pub', ('공직자', '부패방지', '공공기관', '이해충돌', '청탁금지')),
    ('gov', ('공무원', '보안업무', '근로기준', '남녀고용', '국가공무원')),
)


def _group(name: str) -> str:
    for g, keys in GROUPS:
        if any(k in name for k in keys):
            return g
    return 'pub'


def build_graph(conn, names: dict) -> dict:
    """links + laws + regulations -> 법률-내규 관계 지도. **진짜 연결 DB다.**"""
    nodes, seen = [], set()
    for r in conn.execute('SELECT DISTINCT law_id, law_name FROM links WHERE law_id IS NOT NULL'):
        if r['law_id'] in seen:
            continue
        seen.add(r['law_id'])
        nodes.append({'id': 'L' + r['law_id'], 'l': r['law_name'],
                      'g': _group(r['law_name'] or ''), 't': 'law'})
    for r in conn.execute('SELECT DISTINCT reg_id FROM links'):
        nodes.append({'id': 'R' + r['reg_id'], 'l': names.get(r['reg_id'], r['reg_id']),
                      'g': 'rule', 't': 'rule',
                      'arts': conn.execute('SELECT COUNT(DISTINCT article_key) FROM reg_units '
                                           'WHERE reg_id=? AND version_date=(SELECT MAX(version_date) '
                                           'FROM reg_units WHERE reg_id=?)', (r['reg_id'],)*2).fetchone()[0]})
    edges = []
    for r in conn.execute(
            'SELECT reg_id, law_id, relation_type, status, COUNT(*) n FROM links '
            'WHERE law_id IS NOT NULL GROUP BY 1,2,3,4'):
        edges.append(['R' + r['reg_id'], 'L' + r['law_id'], r['relation_type'],
                      r['status'], r['n']])
    articles = {}
    for row in conn.execute("SELECT * FROM links WHERE law_id IS NOT NULL ORDER BY link_id"):
        rid = 'R' + row['reg_id']
        target = row['law_name'] or ''
        for key, suffix in [('jo', '조'), ('hang_law', '항'), ('ho_law', '호')]:
            if row[key]:
                target += f" 제{row[key]}{suffix}"
                if key == 'jo' and row['jo_branch']:
                    target += f"의{row['jo_branch']}"
        if row['law_annex_no']:
            target += f" 별표 {row['law_annex_no']}"
        relation = RELATION_KO.get(row['relation_type'], row['relation_type'])
        if row['status'] == 'candidate':
            relation = '후보 · ' + relation
        links = articles.setdefault(rid, {}).setdefault(row['article_key'] or '전체', [])
        links.append([target, relation, row['confidence'] or 0, 'L' + row['law_id']])
    return {'nodes': nodes, 'edges': edges, 'articles': {
        rid: [{'a': key, 'laws': refs} for key, refs in groups.items()]
        for rid, groups in articles.items()}}


def build_judge(conn, names: dict) -> list[dict]:
    """내규 개정 54건 각각의 flow 2 판정 — '내규 적합성 판단' 화면의 실제 재료.

    업로드를 흉내 내는 대신 **이미 판단해 둔 것**을 보여 준다. 올려서 판단하는 것과
    같은 코드(`branches/b_reg_change`)가 낸 결과다.
    """
    out = []
    for e in conn.execute("SELECT * FROM change_events WHERE source='reg' "
                          'ORDER BY detected_on DESC'):
        fs = conn.execute(
            "SELECT * FROM findings WHERE detected_on = ? AND branch = 'B' AND reg_id = ? "
            'ORDER BY CASE verdict WHEN ? THEN 0 WHEN ? THEN 1 ELSE 2 END, article_key',
            (e['detected_on'], e['object_id'], 'needs_change', 'needs_review')).fetchall()
        if not fs:
            continue
        imps = [_impact(conn, f, names) for f in fs]
        bad = sum(1 for i in imps if i['verdict'] == '수정 필요')
        out.append({
            'reg': names.get(e['object_id'], e['object_id']), 'reg_id': e['object_id'],
            'ver': e['version_key'], 'day': e['detected_on'],
            'stat': [['대조한 판정', len(imps)], ['어긋난 조문', bad],
                     ['영향 없음', sum(1 for i in imps if i['verdict'] == '영향 없음')],
                     ['확인 필요', sum(1 for i in imps if i['verdict'] == '검토 필요')]],
            'items': imps[:40],
        })
    return out


def linked_versions(conn):
    """Index linked articles by revision. Share identical text across versions."""
    texts = {'': 0}
    refs = []
    for link in conn.execute("""
        SELECT DISTINCT reg_id, article_key, law_id, law_name, jo, jo_branch,
                        hang_law, ho_law, relation_type, status
        FROM links WHERE jo IS NOT NULL AND law_id IS NOT NULL AND status != 'rejected'
    """):
        versions = []
        for v in conn.execute("""
            SELECT mst,effective,promulgated FROM law_versions WHERE law_id=?
            ORDER BY effective DESC,promulgated DESC,CAST(mst AS INTEGER) DESC
        """, (link['law_id'],)):
            units = conn.execute("""
                SELECT text,hang,ho FROM law_units
                WHERE law_id=? AND mst=? AND jo=? AND jo_branch=? ORDER BY hang,ho
            """, (link['law_id'],v['mst'],link['jo'],link['jo_branch'] or 0))
            text = ' '.join(u['text'] for u in units if u['text']
                            and (not link['hang_law'] or link['hang_law']==u['hang'])
                            and (not link['ho_law'] or link['ho_law']==u['ho']))
            versions.append([v['effective'],v['promulgated'],v['mst'],texts.setdefault(text,len(texts))])
        refs.append({**dict(link), 'versions': versions})
    return {'texts': list(texts), 'refs': refs}


def reference_versions(conn):
    # Preserve empty revisions too: never fall back to a repealed paragraph.
    return [dict(row) for row in conn.execute('''
        SELECT v.effective AS day, v.promulgated AS pub, v.mst,
               MAX(CASE WHEN u.hang=1 THEN u.text END) AS base,
               MAX(CASE WHEN u.hang=4 THEN u.text END) AS cap
        FROM law_versions v LEFT JOIN law_units u ON u.law_id=v.law_id
          AND u.mst=v.mst AND u.jo=60 AND u.jo_branch=0 AND u.hang IN (1,4)
        WHERE v.law_id='001872'
        GROUP BY v.mst, v.effective, v.promulgated
        ORDER BY v.effective DESC, v.promulgated DESC, CAST(v.mst AS INTEGER) DESC
    ''')]


def build() -> dict:
    with db.connect() as conn:
        names = {r['reg_id']: r['name'] for r in conn.execute('SELECT reg_id, name FROM regulations')}
        data = {
            'built': datetime.now().strftime('%Y-%m-%d %H:%M'),
            'counts': counts(conn),
            'annual': reference_versions(conn),
            'references': linked_versions(conn),
            'watch': json.loads((ROOT/'analysis/watch.json').read_text()) if (ROOT/'analysis/watch.json').exists() else None,
            'laws': build_laws(conn, names),
            'brief': build_brief(conn),
            'graph': build_graph(conn, names),
            'judge': build_judge(conn, names),
            # 사람의 결정 기록. 아직 아무도 결정하지 않았으면 **빈 채로 둔다** — 지어내지 않는다.
            'hist': [dict(r) for r in conn.execute(
                'SELECT d.decided_on, d.decision, d.note, f.reg_id, f.article_key, f.verdict '
                'FROM decisions d JOIN findings f ON f.finding_id = d.finding_id '
                'ORDER BY d.decided_on DESC')],
        }
    html = APP.read_text(encoding='utf-8')
    blob = json.dumps(data, ensure_ascii=False, separators=(',', ':'))
    inject = ('<script>window.KIC_DATA=' + blob.replace('</', '<\\/') + ';</script>\n<script>')
    if '\n<script>' not in html:
        raise SystemExit('app.html 에서 <script> 를 못 찾았다')
    html = html.replace('\n<script>', '\n' + inject, 1)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.with_name('service_logo.png').write_bytes((ROOT / 'web' / 'service_logo.png').read_bytes())
    OUT.write_text(html, encoding='utf-8')
    return data


if __name__ == '__main__':
    d = build()
    c = d['counts']
    config.say(f'{OUT}  ({OUT.stat().st_size/1024:.0f}KB)')
    config.say(f"  법령 변경 {len(d['laws'])}건 · 브리핑 {d['brief']['tot']['act_days']}일"
               f" · 연결 {c['links']} · 판정 {c['findings']} · 결정 {c['decisions']}")
