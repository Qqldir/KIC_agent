"""매일 1회 — 등록 법령의 새 공포분을 받아 영향을 판정하고 브리핑까지 만든다.

재생(replay)이 아니다: 과거를 다시 돌리지 않고 **새로 나온 것만** 덧붙인다. 그래서 사람이
내린 결정이 지워지지 않는다. 갈래 A는 (법령, 버전)으로 걸러 중복을 막고, 갈래 B·C는
그날치만 지우고 다시 넣는다(`_replace`).

돌리는 것: 갈래 A 법령 개정 -> 갈래 C 새 법령 -> 갈래 B 내규 정합성 -> 브리핑
사용: python scripts/watch.py   (publish-watch.ps1 이 자정마다 부른다)
"""
import json, sys, datetime as dt
from pathlib import Path
root = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(root))
from kic_agent.sources import law_api as api
from kic_agent.store import db, build
from kic_agent.parse import law_json
from kic_agent.detect import changes
from kic_agent import pipeline

def refresh():
    api.BASES = api.BASES[:1]
    c = db.connect()
    state = root/'analysis/watch.json'
    start = json.loads(state.read_text())['checked'] if state.exists() else '2026-10-14'
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=9)))
    end = now.date().isoformat()
    print(start,end)
    if end < start: raise ValueError('clock')
    ids = dict(c.execute('select law_id,name from laws'))
    touched = set()
    rows = api.list_promulgated(start,end,False)
    if len(rows)>=5000: raise ValueError('Split the date range')
    print(len(rows))
    for x in sorted(rows,key=lambda item:item['시행일자']):
        lid = x['법령ID']
        if lid not in ids: continue
        name = ids[lid]
        mst, eff, prom = (x[k] for k in ('법령일련번호','시행일자','공포일자'))
        day = api._iso(prom)
        if c.execute('select 1 from change_events where object_id=? and version_key=?',(lid,mst)).fetchone(): continue
        if not (api.NEW_DIR/day/'list.json').exists():
            api.list_promulgated(day,use_cache=False)
        data = api.get_body(mst,eff,day,name)
        if not data: raise ValueError(name)
        path = law_json.folder_of(name)/f'{eff}_{mst}.json'
        if not path.exists(): path.write_text(api.scrub(json.dumps(data,ensure_ascii=False)),encoding='utf8')
        v = law_json.load(path)
        if (v.law_id,v.mst,v.promulgated,v.effective)!=(lid,mst,prom,eff): raise ValueError(name, v.mst,v.promulgated,v.effective)
        old = changes.previous_version(name,v)
        if not old: raise ValueError(name)
        change = changes.LawChange(law_name=name,law_id=lid,old=old,new=v,units=changes.diff_versions(old,v),annexes=changes.diff_annexes(old,v))
        findings = pipeline.a_law_change.analyze(c,change,as_of=day)
        print(name,day,len(change.units),len(findings))
        if not c.execute('select 1 from law_versions where mst=?',(mst,)).fetchone(): build.insert_version(c,v)
        pipeline._save_event(c,day,change,'law',commit=False)
        pipeline._save_findings(c,day,findings,change,commit=False)
        c.commit()
        touched.add(day)
    touched.add(end)
    for day in sorted(touched):
        new_laws(c,day)
        reg_changes(c,day)
        briefing(c,day)
    tmp = state.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(checked=end,time=now.strftime('%H:%M'),start=start,rows=len(rows),since='2026-10-14')))
    tmp.replace(state)


def _replace(c, day, branch, findings):
    """그 갈래의 그날치만 지우고 다시 넣는다 — 두 번 돌려도 쌓이지 않게 (#040과 같은 뜻).

    갈래 A 행은 건드리지 않는다. 위쪽은 (법령, 버전)으로 이미 걸러 중복이 생기지 않고,
    여기서 통째로 지우면 **오늘 받은 법령 개정 판정까지 날아간다.**
    """
    c.execute("delete from decisions where finding_id in "
              "(select finding_id from findings where detected_on=? and branch=?)",(day,branch))
    c.execute('delete from findings where detected_on=? and branch=?',(day,branch))
    if findings: pipeline._save_findings(c,day,findings,commit=False)
    c.commit()


def new_laws(c, day):
    """flow 1b — 그날 제정된 법령이 KIC와 관련 있나 (갈래 C).

    그날 공포분 목록·본문을 받아 둔 날만 돈다. `refresh()` 가 이미 받아 둔다.
    """
    if not pipeline.new_law_cached(day): return
    from kic_agent.branches import c_new_law
    _, found = c_new_law.run_day(day, verbose=False)
    # **이미 추적 중인 법령은 뺀다.** 갈래 C 의 관문(`known_law_ids`)은 내규가 **명시적으로
    # 인용한** 법령만 '아는 법령'으로 세는데, 국가재정법처럼 의미 검색 후보 연결만 있는 법령은
    # 거기 안 걸린다. 그래서 그 법이 타법개정될 때마다 '**새 법령**'으로 잡혔다 — 2006년 법인데.
    # 재생에서는 그 시점 PDF로 판단해야 누수가 없으므로 그 관문을 그대로 두고,
    # **운영 경로에서만** 지금 받아 둔 법령인지로 한 번 더 거른다.
    tracked = {n for (n,) in c.execute('select name from laws')}
    kept = [f for f in found if f.law_name not in tracked]
    if len(kept) != len(found):
        print('  갈래 C 제외(이미 추적 중 — 갈래 A 소관):',
              sorted({f.law_name for f in found if f.law_name in tracked}))
    _replace(c,day,'C',kept)
    if kept: print('  새 법령 판정',day,len(kept))


def reg_changes(c, day):
    """flow 2 — 그날 개정된 KIC 내규가 상위 법령과 어긋나지 않는지 (갈래 B).

    **운영에서는 ALIO 최종수정일 감시가 있어야 한다**(B24, 미구현). 지금은 받아 둔 PDF의
    개정일로만 트리거되므로, 새 내규 PDF를 넣기 전에는 거의 돌지 않는다.
    """
    rcs = changes.reg_revised_on(c,day)
    if not rcs: return
    from kic_agent.branches import b_reg_change
    found = []
    for rc in rcs:
        if not c.execute('select 1 from change_events where detected_on=? and source=? and '
                         'object_id=? and version_key=?',(day,'reg',rc.reg_id,rc.version)).fetchone():
            pipeline._save_reg_event(c,day,rc)
        found += b_reg_change.analyze(c,rc.reg_id,rc.version,as_of=day,articles=rc.articles or None)
    _replace(c,day,'B',found)
    print('  내규 개정 판정',day,len(found))


def briefing(c, day):
    """그날 판정을 사람이 읽는 브리핑으로. 내용이 없는 날은 파일을 쓰지 않는다."""
    from kic_agent import brief
    from kic_agent.branches.a_law_change import Finding
    rows = c.execute('select * from findings where detected_on=?',(day,)).fetchall()
    found = []
    for r in rows:
        ev = json.loads(r['evidence_json'] or '{}')
        found.append(Finding(branch=r['branch'],reg_id=r['reg_id'] or '',article_key=r['article_key'] or '',
            hang=r['hang'] or 0,verdict=r['verdict'],relation_type=r['relation_type'] or '',
            law_name=ev.get('law_name',''),law_unit=ev.get('law_unit',''),rationale=r['rationale'] or '',
            evidence_law=ev.get('law') or [],evidence_reg=ev.get('reg') or [],
            due_date=r['due_date'] or '',confidence=r['confidence'] or 0,
            link_method=ev.get('link_method',''),draft_text=r['draft_text'] or '',
            evidence_synth=bool(ev.get('synth'))))
    b = brief.build(c,day,findings=found)
    if not b.empty:
        print('  브리핑',day,b.counts()); return
    # **빈 날이 되면 전에 쓴 파일을 지운다.** `brief.build` 는 빈 날에 파일을 안 쓸 뿐
    # 이미 있는 것을 치우지는 않는다. 판정이 철회되면(오늘 국가재정법처럼) 어제 쓴
    # '수정 필요 1건' 브리핑이 그대로 남아 배포된다 — 없는 지적을 있다고 말하게 된다.
    for suffix in ('.md','.html'):
        stale = (root/'analysis/briefings'/(day+suffix))
        if stale.exists(): stale.unlink(); print('  철회된 브리핑 삭제',stale.name)


if __name__=='__main__': refresh()
