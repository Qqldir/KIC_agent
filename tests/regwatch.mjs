import fs from 'node:fs';
import vm from 'node:vm';
import assert from 'node:assert/strict';
const html=fs.readFileSync('site/app/index.html','utf8');
assert.match(html,/김준법 · 준법지원실 · 관리자/);
assert.match(html,/<b>박검토<\/b>/);
const nodes={};
const document={querySelectorAll:()=>[],getElementById(id){
 return nodes[id]??={classList:{remove(){},add(){}},addEventListener(){},focus(){},scrollIntoView(){},replaceChildren(){}};
}};
const ctx=vm.createContext({document,window:{scrollTo(){}},assert,clearTimeout(){},setTimeout(){},console});
for(const [,code] of html.matchAll(/<script>([\s\S]*?)<\/script>/g)) vm.runInContext(code,ctx);
vm.runInContext(`
assert.equal(ME.name,'김준법');
for(const [key,fn] of Object.entries(VIEWS)){
 if(key==='lawDetail') continue;
 const output=fn();
 assert.ok(output.length,key);
}
assert.ok(!viewLaw().includes('검토 상태'));
assert.ok(LAWS.every(x=>x.relation&&x.analysis!=='미완료'));
for(const rel of new Set(LAWS.map(x=>x.relation))){
 S.f.relation=rel;
 assert.equal(filtered().length,LAWS.filter(x=>x.relation===rel).length);
}
S.f.relation='전체';
const event=LAWS.find(x=>x.detected==='2025-07-22' && x.name==='국가공무원 복무규정');
assert.equal(event.impacts[0].art,'제17조');
assert.ok(event.ai.draft.includes('승인하여야 한다'));
assert.ok(!event.ai.draft.includes('period:'));
go('lawDetail',event.id);
assert.ok(document.getElementById('view').innerHTML.includes('제17조'));
for(const n of GN.filter(n=>n.t==='rule')){
 GS.sel=n.id;GS.node=n.id;GS.rule=n.id;GS.tab='rule';viewGraph();viewNode();
 if(n.l==='휴가세칙')assert.ok(mapPanel().includes('상위 법령 2개'));
 assert.ok(!mapPanel().includes('undefined'),n.l);
}
go('rule');
JUDGE.date='2024-07-02';
for(const [base,cap,count] of [[10,20,2],[15,25,0],[15,20,1]]){
 JUDGE.text='제5조(연차휴가) ① 전년도 8할 이상 출근한 직원에게 연차휴가 '+base+'일을 부여한다. ② 가산휴가를 포함한 총 휴가일수는 '+cap+'일을 한도로 한다.';
 runJudge();
 assert.equal(JUDGE.result.checks.length,2);
 assert.equal(JUDGE.result.checks.filter(x=>x.diff).length,count);
 assert.ok(document.getElementById('view').innerHTML.includes(summaryOf(JUDGE.result)));
}
JUDGE.text='제99조(회의실) 회의실은 사전 예약 후 사용한다.';
runJudge();
assert.equal(JUDGE.result.checks.length,0);
assert.ok(comparison(JUDGE.result).includes('미판정'));
setJsel(0);
assert.ok(viewRule().includes('적합성 판단 결과'));
const t=document.getElementById('cmt');
t.value='의견';
const btn={parentElement:{previousElementSibling:{textContent:'초안'}}};
appendDraft(btn); appendDraft(btn);
assert.equal(t.value,'의견\\n\\n초안');
`,ctx);

vm.runInContext(`
assert.match(linkedEvidence({rule:'휴가세칙',text:'제17조(모성보호)',date:'2025-07-22'}),/승인해야 한다/);
assert.equal(linkedEvidence({rule:'휴가세칙',text:'제99조(회의실)',date:'2025-07-22'}),'');
assert.equal(new Set(LAWS.map(eventKey)).size,LAWS.length);
for(const row of BRIEFS){
 go('brief');openBrief(row.d);
 assert.ok(!document.getElementById('briefTargets').innerHTML?.includes('찾지 못했습니다'));
}
go('lawDetail',event.id);
document.getElementById('cmt').value='담당자 검토 의견';
`,ctx);
await vm.runInContext('saveDraft(event.id)',ctx);
assert.equal(vm.runInContext('histRows()[0].lawId',ctx),vm.runInContext('event.id',ctx));
assert.equal(vm.runInContext('histRows()[0].note',ctx),'담당자 검토 의견');
for(const page of vm.runInContext('Object.values(VIEWS).map(fn=>fn())',ctx)){
 for(const [,handler] of page.matchAll(/on(?:click|input|change)="([^"]*)"/g)){
   new vm.Script('(function(event){'+handler.replaceAll('&quot;','"')+'})');
 }
}
await vm.runInContext("recordDecision(event.id,'검토 완료')",ctx);
assert.equal(vm.runInContext('event.review',ctx),'검토 완료');
vm.runInContext("document.getElementById('cmt').value=''",ctx);
await vm.runInContext("recordDecision(event.id,'반영 확인')",ctx);
assert.equal(vm.runInContext('event.review',ctx),'검토 완료');
vm.runInContext("document.getElementById('cmt').value='2025-09판 제17조'",ctx);
await vm.runInContext("recordDecision(event.id,'반영 확인')",ctx);
assert.equal(vm.runInContext('event.review',ctx),'반영 확인');
ctx.fetch=async()=>({ok:true,json:async()=>({storage:true,rows:[],states:[
 {finding_key:vm.runInContext('eventKey(event)',ctx),decision:'부서 협의'}]})});
vm.runInContext('SAVED=[]',ctx);
await vm.runInContext('loadDecisions()',ctx);
assert.equal(vm.runInContext('event.review',ctx),'부서 협의');
vm.runInContext(`
const wrap='제5조(연차휴가) ① 전년도 8할 이상 출근한 직원에게\\n연차휴가 10일을 부여한다. ② 가산휴가를 포함한 총 휴가일수는 1일씩 가산하여 20일을 한도로 한다.';
const result=compareAnnual(wrap,'휴가세칙','2025-07-22',D.annual);
assert.deepEqual(result.checks.map(x=>x.actual),[10,20]);
const maternal={rule:'휴가세칙',date:'2026-01-01',text:'제17조(모성보호) ① 검진휴가 신청은 승인한다. ② 모성보호시간을 부여할 수 있다.',checks:[]};
assert.match(ruleAdvice(maternal),/단서 초안/);
assert.equal(referencesFor(maternal).length,1);
assert.doesNotMatch(ruleAdvice({...maternal,text:maternal.text+' 신청하면 승인해야 한다.'}),/단서 초안/);
`,ctx);
console.log('Regwatch UI checks passed');