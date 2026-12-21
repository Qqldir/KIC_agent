import * as CFB from 'cfb';
import {unzipSync,inflateSync} from 'fflate';

function hwp(bytes){
 const file=CFB.read(bytes,{type:'array'});
 const header=CFB.find(file,'FileHeader')?.content;
 if(!header||header.length<40||header[35]!==5)throw Error('HWP 5 문서만 지원합니다.');
 if(header[36]&6)throw Error('암호 또는 배포용 문서는 해제된 원본을 선택하세요.');
 const names=file.FullPaths.filter(n=>/BodyText\/Section\d+$/.test(n)).sort((a,b)=>a.localeCompare(b,'en',{numeric:true}));
 const out=[];
 for(const name of names){
   let data=file.FileIndex[file.FullPaths.indexOf(name)].content;
   if(header[36]&1)data=inflateSync(data);
   const view=new DataView(data.buffer,data.byteOffset,data.byteLength);
   for(let i=0;i+4<=data.length;){
     const h=view.getUint32(i,true);i+=4;
     let len=h>>>20;
     if(len===4095){len=view.getUint32(i,true);i+=4;}
     const end=i+len;
     if(end>data.length)throw Error('HWP 본문 손상');
     if((h&1023)===67){
       let text='';
       for(let j=i;j+1<end;j+=2){
         const ch=view.getUint16(j,true);
         if(ch>=32)text+=String.fromCharCode(ch);
         else if(ch===10)text+='\n';
         else if(ch===9||ch===30||ch===31)text+=' ';
         if((ch>=1&&ch<=9)||ch===11||ch===12||(ch>=14&&ch<=23))j+=14;
       }
       out.push(text);
     }
     i=end;
   }
 }
 return out.join('\n');
}
function docx(bytes){
 const xml=unzipSync(bytes,{filter:e=>e.name==='word/document.xml'&&e.originalSize<20000000})['word/document.xml'];
 if(!xml)throw Error('DOCX 본문을 읽을 수 없습니다.');
 const doc=new DOMParser().parseFromString(new TextDecoder().decode(xml),'application/xml');
 return Array.from(doc.getElementsByTagNameNS('*','p'),p=>Array.from(p.getElementsByTagNameNS('*','t'),t=>t.textContent).join('')).join('\n');
}
async function pdf(bytes){
 const lib=await import('./pdf.js');
 lib.GlobalWorkerOptions.workerSrc=new URL('./pdf.worker.js',import.meta.url).href;
 const task=lib.getDocument({data:bytes,cMapUrl:new URL('./cmaps/',import.meta.url).href,cMapPacked:true,isEvalSupported:false});
 try{
   const doc=await task.promise, pages=[];
   if(doc.numPages>150)throw Error('150쪽 이하 PDF를 선택하세요.');
   for(let i=1;i<=doc.numPages;i++){
     const page=await doc.getPage(i);
     const {items}=await page.getTextContent();
     const lines=items.map(x=>(x.str||'')+(x.hasEOL?'\n':'')).join('');
     if(!lines.trim())throw Error(i+'쪽에서 텍스트를 추출하지 못했습니다. OCR로 변환한 문서를 선택하세요.');
     pages.push(lines);
   }
   return pages.join('\n');
 }finally{await task.destroy()}
}
export async function extract(file){
 if(file.size>10000000)throw Error('10MB 이하 파일만 지원합니다.');
 const bytes=new Uint8Array(await file.arrayBuffer());
 const readers={pdf,docx,hwp,txt:b=>new TextDecoder('utf-8',{fatal:true}).decode(b)};
 const reader=readers[file.name.split('.').pop().toLowerCase()];
 if(!reader)throw Error('PDF, DOCX, HWP 5, TXT를 선택하세요.');
 const text=(await reader(bytes)).normalize('NFC').trim();
 if(!text||text.length>500000)throw Error('본문이 비어 있거나 50만자를 초과합니다.');
 return text;
}

