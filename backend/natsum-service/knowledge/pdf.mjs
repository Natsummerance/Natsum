// Use Gloom's locked PDF.js + CMaps in a disposable, text-only process.
// No canvas, URL, image renderer, page scripts or embedded file execution.
import {fileURLToPath} from 'node:url';
import {existsSync} from 'node:fs';
const installed = new URL('../../../node_modules/pdfjs-dist/', import.meta.url);
const local = new URL('../../../frontend/gloom-app/node_modules/pdfjs-dist/', import.meta.url);
const root = existsSync(new URL('legacy/build/pdf.mjs',installed)) ? installed : local;
// The display module allocates a canvas scale matrix at module load, even
// though the worker's getTextContent never calls the painting path.
globalThis.DOMMatrix ??= class TextOnlyMatrix {};
console.log = console.warn = (...args) => console.error(...args);
const {getDocument,GlobalWorkerOptions,VerbosityLevel} = await import(new URL('legacy/build/pdf.mjs',root));
GlobalWorkerOptions.workerSrc = new URL('legacy/build/pdf.worker.mjs',root).href;
const chunks=[];
for await (const data of process.stdin) chunks.push(data);
// PDF.js checks for a literal trailing '/' before reading the directory
// with Node fs. Preserve drive letters, spaces and Unicode on Windows.
const directory=name=>fileURLToPath(new URL(name+'/',root)).replaceAll('\\','/');
const task=getDocument({
  data:Uint8Array.from(Buffer.concat(chunks)), isEvalSupported:false, useSystemFonts:false,
  disableFontFace:true, enableXfa:false, useWasm:false, verbosity:VerbosityLevel.ERRORS,
  cMapUrl:directory('cmaps'), cMapPacked:true,
  standardFontDataUrl:directory('standard_fonts'),
});
try {
  const doc=await task.promise, pages=[];
  if (doc.numPages>4000) throw Error('too many pages');
  let chars=0;
  for(let pageNo=1;pageNo<=doc.numPages;pageNo++){
    const page=await doc.getPage(pageNo);
    const content=await page.getTextContent();
    const text=content.items.map(x=>typeof x.str==='string'?x.str+(x.hasEOL?'\n':''):'').join('').trim();
    if(text) pages.push([pageNo,text]);
    if((chars+=text.length)>16*1024**2) throw Error('document too large');
    page.cleanup();
  }
  process.stdout.write(JSON.stringify(pages));
}finally{await task.destroy()}
