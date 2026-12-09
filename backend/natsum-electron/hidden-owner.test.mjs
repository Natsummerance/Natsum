import {test} from 'node:test';
import {strict as assert} from 'node:assert';
import {mkdtemp,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {spawn} from 'node:child_process';

test('original Electron preload and sandbox retain their real isolation and owner checks',async()=>{
 const profile=await mkdtemp(join(tmpdir(),'natsum-electron-owner-'));
 const runtime=fileURLToPath(new URL('../../runtime/deps/electron/darwin-arm64/Electron.app/Contents/MacOS/Electron',import.meta.url));
 const env={...process.env,NATSUM_ELECTRON_OWNER_FIXTURE:profile,GLOOM_DATA_BASE_DIR:profile,
  GLOOM_DESKTOP_APPLICATION_NAME:'Natsum Owner Fixture',GLOOM_DESKTOP_USER_DATA_DIR:join(profile,'userData'),GLOOM_DESKTOP_SESSION_DATA_DIR:join(profile,'sessionData')};
 delete env.ELECTRON_RUN_AS_NODE;
 try{
  const child=spawn(runtime,[fileURLToPath(new URL('./hidden-owner-fixture.mjs',import.meta.url))],{env,stdio:['ignore','pipe','pipe']});
  const output=[];child.stdout.on('data',value=>output.push(String(value)));child.stderr.on('data',value=>output.push(String(value)));
  const timer=setTimeout(()=>child.kill('SIGTERM'),25000);
  const code=await new Promise((resolve,reject)=>{child.once('error',reject);child.once('exit',resolve);}).finally(()=>clearTimeout(timer));
  const failure=await readFile(join(profile,'failure.json'),'utf8').catch(()=>null);
  const stage=await readFile(join(profile,'stage.txt'),'utf8').catch(()=>null);
  assert.equal(code,0,(failure??stage??'')+'\n'+output.join('').slice(-4000));
  assert.equal(failure,null,failure);
  const result=JSON.parse(await readFile(join(profile,'result.json'),'utf8'));
  assert.equal(result.externalRequests,0);assert.equal(result.sandbox.originalGuest,true);assert.equal(result.mainBootstrapConnected,false);
 }finally{await rm(profile,{recursive:true,force:true});}
});
