import {build} from 'esbuild';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const file=new URL('./natsum-text-attachments.ts',import.meta.url).pathname;
const bundled=await build({entryPoints:[file],bundle:true,platform:'node',format:'esm',write:false});
const {createTextAttachments,inputWithAttachments,textFileLimit,binaryFileLimit}=await import('data:text/javascript;base64,'+Buffer.from(bundled.outputFiles[0].text).toString('base64'));

const pngHeader=[0x89,0x50,0x4e,0x47,0x0d,0x0a,0x1a,0x0a,1,2,3,4];
const pngBytes=()=>new Uint8Array(pngHeader);

test('text attachments keep the existing staging behavior',async()=>{
  const attachments=createTextAttachments(()=>'session-1');
  const ref=await attachments.put('session-1',new File(['hello 世界'],'notes.txt',{type:'text/plain'}));
  assert.match(ref.ref,/^natsum-text:/);
  assert.equal(ref.fileName,'notes.txt');
  assert.equal(ref.mime,'text/plain;charset=utf-8');
  const resolved=attachments.resolve('session-1',[ref]);
  assert.equal(resolved[0].text,'hello 世界');
  assert.equal(resolved[0].dataBase64,undefined);
  const reference=attachments.reference('session-1',ref.ref);
  assert.equal(reference.fileName,'notes.txt');
  assert.equal('text' in reference,false);
  attachments.release('session-1',ref.ref);
  assert.throws(()=>attachments.resolve('session-1',[ref]),/附件已失效/);
});

test('pasted screenshot beyond the 64 KiB text limit stages as binary with base64 payload',async()=>{
  const attachments=createTextAttachments(()=>'session-1');
  const size=128*1024;
  const bytes=new Uint8Array(size);bytes.set(pngBytes(),0);
  const ref=await attachments.put('session-1',new File([bytes],'pasted-attachment-1.png',{type:'image/png'}));
  assert.match(ref.ref,/^natsum-attachment:/);
  assert.equal(ref.mime,'image/png');
  assert.equal(ref.bytes,size);
  const resolved=attachments.resolve('session-1',[ref]);
  assert.equal(resolved[0].text,'');
  assert.equal(resolved[0].mediaType,'image/png');
  assert.equal(resolved[0].dataBase64.length,Math.ceil(size/3)*4);
  const decoded=Uint8Array.from(atob(resolved[0].dataBase64),character=>character.charCodeAt(0));
  assert.deepEqual(Array.from(decoded.subarray(0,pngHeader.length)),pngHeader);
  assert.equal(decoded.length,size);
});

test('nameless clipboard image still hits the name guard (the UI paste layer supplies fallback names)',async()=>{
  const attachments=createTextAttachments(()=>'session-1');
  await assert.rejects(attachments.put('session-1',new File([pngBytes()],'',{type:'image/png'})),/附件文件名无效/);
});

test('image bytes do not consume the 256 KiB per-turn text batch budget',async()=>{
  const attachments=createTextAttachments(()=>'session-1');
  const textRef=await attachments.put('session-1',new File([new Uint8Array(60*1024).fill(0x61)],'notes.txt',{type:'text/plain'}));
  const imageBytes=new Uint8Array(5*1024*1024);imageBytes.set(pngBytes(),0);
  const imageRef=await attachments.put('session-1',new File([imageBytes],'shot.png',{type:'image/png'}));
  const resolved=attachments.resolve('session-1',[textRef,imageRef]);
  assert.equal(resolved.length,2);
  assert.equal(resolved[1].dataBase64!==undefined,true);
});

test('binary over the 20 MiB limit is rejected with a localized message',async()=>{
  const attachments=createTextAttachments(()=>'session-1');
  const huge=new File([new Uint8Array(binaryFileLimit+1)],'huge.png',{type:'image/png'});
  await assert.rejects(attachments.put('session-1',huge),/20 MiB/);
});

test('text limit still enforced for text files',async()=>{
  const attachments=createTextAttachments(()=>'session-1');
  await assert.rejects(
    attachments.put('session-1',new File([new Uint8Array(textFileLimit+1).fill(0x61)],'big.txt',{type:'text/plain'})),
    /64 KiB/,
  );
});

test('mislabeled binary content is sniffed from bytes when metadata is empty',async()=>{
  const attachments=createTextAttachments(()=>'session-1');
  const ref=await attachments.put('session-1',new File([pngBytes()],'blob.dat',{type:''}));
  assert.match(ref.ref,/^natsum-attachment:/);
  assert.equal(ref.mime,'application/octet-stream');
});

test('binary staged budget is separate from the text staged budget',async()=>{
  const attachments=createTextAttachments(()=>'session-1');
  // 8 MiB stagedLimit is the TEXT budget; binaries get 40 MiB, so ~9 MiB of images
  // (past the old shared budget) must stage without tripping 草稿附件空间已满.
  const chunk=4*1024*1024;
  const refs=[];
  for(let index=0;index<3;index+=1){
    const bytes=new Uint8Array(chunk);bytes.set(pngBytes(),0);
    refs.push(await attachments.put('session-1',new File([bytes],`shot-${index}.png`,{type:'image/png'})));
  }
  assert.equal(attachments.resolve('session-1',refs).length,3);
});

test('inputWithAttachments carries a descriptor instead of base64 for binary entries',()=>{
  const text=inputWithAttachments({text:'look',textAttachments:[
    {ref:'natsum-text:x',fileName:'notes.txt',mime:'text/plain;charset=utf-8',bytes:5,text:'hello'},
    {ref:'natsum-attachment:y',fileName:'shot.png',mime:'image/png',bytes:1234,text:'',mediaType:'image/png',dataBase64:'A'.repeat(300)},
  ]});
  assert.match(text,/"name":"notes\.txt","content":"hello"/);
  assert.match(text,/"name":"shot\.png","mediaType":"image\/png","bytes":1234,"encoding":"base64"/);
  assert.equal(text.includes('A'.repeat(300)),false,'base64 payload must not enter the prompt');
});

test('session switch and invalid names keep existing guards',async()=>{
  const attachments=createTextAttachments(()=>'session-1');
  await assert.rejects(attachments.put('session-2',new File(['x'],'notes.txt',{type:'text/plain'})),/会话已切换/);
  await assert.rejects(attachments.put('session-1',new File(['x'],'bad/name.txt',{type:'text/plain'})),/文件名无效/);
});