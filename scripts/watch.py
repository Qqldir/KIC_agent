"""Refresh registered laws without replaying or deleting prior decisions."""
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
    tmp = state.with_suffix('.tmp')
    tmp.write_text(json.dumps(dict(checked=end,time=now.strftime('%H:%M'),start=start,rows=len(rows),since='2026-10-14')))
    tmp.replace(state)
if __name__=='__main__': refresh()
