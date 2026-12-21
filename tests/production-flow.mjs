import {JSDOM} from 'jsdom';
import fs from 'node:fs';
import assert from 'node:assert/strict';
const origin='https://kic-regwatch.vercel.app';
const code=fs.readFileSync(process.argv[2],'utf8').trim();
assert.match(String(code.length),/^36$/);
const wait=async fn=>{for(let i=0;i<600;i++){if(fn())return;await new Promise(r=>setTimeout(r,200))}throw Error('timeout')};
async function open(){
 let loaded=false,cloud=false;
 const response=await fetch(origin+'/app/',{cache:'no-store'});
 assert.ok(response.ok);
 const {window:w}=new JSDOM(await response.text(),{url:response.url,runScripts:'dangerously',beforeParse(w){
 w.scrollTo=()=>{};w.HTMLElement.prototype.scrollIntoView=()=>{};
 w.fetch=async(path,opts)=>{
 assert.ok(['/api/analyze','/api/decisions'].includes(path));
 const r=await fetch(origin+path,{...opts,redirect:'error'});
 if(opts.method==='POST'&&path==='/api/analyze') console.log((await r.clone().json()).model);
 console.log(path,r.status);
 if(path==='/api/analyze'&&opts.method==='GET')cloud=true;
 if(path==='/api/decisions'&&!opts.method)loaded=true;
 return r;
 }
 }});
 await wait(()=>loaded&&cloud&&w.eval('STORAGE'));
 w.eval("go('lawDetail',LAWS.find(x=>x.detected==='2025-07-22'&&x.name==='국가공무원 복무규정').id)");
 return w;
}
let w=await open();
const q=s=>w.document.querySelector(s), click=t=>[...w.document.querySelectorAll('button')].find(b=>b.textContent.trim()===t).click();
for(let i=0;i<3;i++){
 const select=q('.intent');select.selectedIndex=i;
 const mode=select.options[select.selectedIndex].textContent.trim();
 const label=(i===1?'[대비표 검증 · ':'[출처 검증 · ')+mode+' · 업무 판단 아님]';
 if([...w.document.querySelectorAll('.cmt')].some(c=>c.textContent.includes(label))){console.log(mode,'already saved');continue}
 q('.access').value=code;click('초안 생성');
 await wait(()=>!q('.ai-panel').dataset.busy);
 const draft=q('.answer').value.trim();
 console.log(mode,draft.length,q('.progress').textContent.slice(0,100),draft.slice(0,95));
 assert.ok(draft.length>100&&!draft.includes(code));
 assert.ok(draft.includes('국가공무원 복무규정 제20조 제4항'));
 assert.doesNotMatch(draft.replace(/[*\s「」]/g,''),/복무규정제17조|휴가세칙제20조/);
 if(i===1)assert.ok(draft.includes('| 현행 내규 | 조건부 개정안 |')&&draft.includes('개정 사유'));
 q('#cmt').value=label;click('초안을 코멘트에 추가');
 const note=q('#cmt').value;
 assert.equal(note,label+'\n\n'+draft);
 assert.ok(note.length<=12000);
 click('저장');
 const saved=()=>[...w.document.querySelectorAll('.cmt')].some(c=>c.textContent.includes(note));
 await wait(saved);
 w.close();w=await open();assert.ok(saved());console.log('reload OK');
}
w.close()
