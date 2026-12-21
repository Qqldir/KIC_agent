import {copyFileSync} from 'node:fs';
for(const name of ['pdf','pdf.worker'])copyFileSync('node_modules/pdfjs-dist/build/'+name+'.min.mjs','site/app/'+name+'.js');
import {cpSync} from 'node:fs'; cpSync('node_modules/pdfjs-dist/cmaps','site/app/cmaps',{recursive:true});
