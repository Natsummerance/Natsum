import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,readFile,writeFile,rm,readdir} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
const profile=await mkdtemp(join(tmpdir(),'natsum-original-platform-'));
process.env.HOME=profile;process.env.GLOOM_DATA_BASE_DIR=profile;process.env.NATSUM_SYSTEM_HOME=profile;
const {dispatchNativePlatform}=await import('../src/platform.mjs');
process.once('exit',()=>{});
test.after(()=>rm(profile,{recursive:true,force:true}));
test('original text attachment returns UTF8 bytes and original safe .txt filename',async()=>{
 const result=await dispatchNativePlatform('createTempTextAttachment',[{text:'中文 fixture',filename:'../pasted:name'}]);
 assert.equal(await readFile(result.localPath,'utf8'),'中文 fixture');
 assert.ok(result.localPath.startsWith(profile+'/'));assert.ok(result.filename.endsWith('.txt'));
 assert.equal(result.sizeBytes,Buffer.byteLength('中文 fixture'));
 await assert.rejects(dispatchNativePlatform('createTempTextAttachment',[{text:''}]),/empty/);
});
test('original artifact accepts original IDs, rejects invalid version, preserves existing external edits',async()=>{
 const payload={runId:'Report/中文',artifactId:' .a/b ',version:1,fileName:'result.txt',dataBase64:Buffer.from('fixture').toString('base64')};
 const result=await dispatchNativePlatform('materializeWorkflowArtifactFile',[payload]);
 assert.equal(await readFile(result.localPath,'utf8'),'fixture');assert.ok(result.localPath.startsWith(profile+'/'));
 await writeFile(result.localPath,'edited externally');
 const second=await dispatchNativePlatform('materializeWorkflowArtifactFile',[{...payload,dataBase64:Buffer.from('different').toString('base64')}]);
 assert.equal(second.localPath,result.localPath);assert.equal(await readFile(second.localPath,'utf8'),'edited externally');
 await assert.rejects(dispatchNativePlatform('materializeWorkflowArtifactFile',[{...payload,version:0}]),/invalid/);
 assert.ok((await readdir(join(result.localPath,'..'))).every(name=>!name.endsWith('.partial')));
});
test('original artifact 20MiB cap and strict wire bytes are retained',async()=>{
 await assert.rejects(dispatchNativePlatform('materializeWorkflowArtifactFile',[{runId:'r',artifactId:'a',version:1,fileName:'x',bytes:new Uint8Array(20*1024*1024+1)}]),/too large/);
 await assert.rejects(dispatchNativePlatform('materializeWorkflowArtifactFile',[{runId:'r',artifactId:'a',version:1,fileName:'x',dataBase64:'bad***'}]),/Invalid artifact bytes/);
 await assert.rejects(dispatchNativePlatform('runShell',[]),/Unsupported/);
});
