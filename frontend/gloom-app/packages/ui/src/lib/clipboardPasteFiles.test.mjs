import {build} from 'esbuild';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const file=new URL('./clipboardPasteFiles.ts',import.meta.url).pathname;
const bundled=await build({entryPoints:[file],bundle:true,platform:'node',format:'esm',write:false});
const {collectClipboardPasteFiles}=await import('data:text/javascript;base64,'+Buffer.from(bundled.outputFiles[0].text).toString('base64'));

function fileItem(file){return {kind:'file',getAsFile:()=>file};}
function stringItem(type='text/plain'){return {kind:'string',type,getAsFile:()=>null};}
function clipboard(files,items){
  // DataTransferItemList 走索引访问器；数组同时提供 length 与 [index]，与真实行为一致。
  return {files,items:items??null};
}

test('files non-empty: used as-is without double counting items',()=>{
  const png=new File([new Uint8Array([1,2,3])],'shot.png',{type:'image/png'});
  const result=collectClipboardPasteFiles(clipboard([png],[fileItem(png),stringItem()]));
  assert.equal(result.length,1);
  assert.equal(result[0],png);
});

test('macOS image-only payload: empty files falls back to items kind=file',async()=>{
  const png=new File([new Uint8Array([0x89,0x50,0x4e,0x47])],'',{type:'image/png'});
  const result=collectClipboardPasteFiles(clipboard([],  [fileItem(png),stringItem()]));
  assert.equal(result.length,1);
  assert.equal(result[0].type,'image/png');
  assert.match(result[0].name,/^pasted-attachment-\d+\.png$/);
  assert.deepEqual([...new Uint8Array(await result[0].arrayBuffer())],[0x89,0x50,0x4e,0x47]);
});

test('named clipboard file keeps identity and name through the items fallback',()=>{
  const pdf=new File([new Uint8Array([0x25,0x50,0x44,0x46])],'report.pdf',{type:'application/pdf'});
  const result=collectClipboardPasteFiles(clipboard([],[fileItem(pdf)]));
  assert.equal(result[0],pdf);
  assert.equal(result[0].name,'report.pdf');
});

test('items without usable files: non-file items and null getAsFile are skipped',()=>{
  const gif=new File([new Uint8Array([0x47,0x49,0x46,0x38])],'anim.gif',{type:'image/gif'});
  const result=collectClipboardPasteFiles(clipboard([],[stringItem('text/html'),{kind:'file',getAsFile:()=>null},fileItem(gif)]));
  assert.equal(result.length,1);
  assert.equal(result[0].name,'anim.gif');
});

test('no files and no items: empty result',()=>{
  const result=collectClipboardPasteFiles(clipboard([],null));
  assert.deepEqual(result,[]);
});

test('nameless file from the files list also receives a MIME-based fallback name',()=>{
  const jpg=new File([new Uint8Array([0xff,0xd8,0xff,0xd8])],'',{type:'image/jpeg'});
  const result=collectClipboardPasteFiles(clipboard([jpg],null));
  assert.equal(result.length,1);
  assert.match(result[0].name,/^pasted-attachment-\d+\.jpg$/);
});