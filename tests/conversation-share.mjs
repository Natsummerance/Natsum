import test from 'node:test';
import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {once} from 'node:events';
import {mkdtemp,mkdir,writeFile,readFile,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join,resolve} from 'node:path';
import {createRequire} from 'node:module';
import {createNatsumConversationShareServices} from '../backend/natsum-core/src/conversation-share.mjs';
import {withLocalAccount} from '../backend/natsum-core/src/local-dispatch.mjs';
import {shareMethods} from '../backend/natsum-core/src/share-methods.mjs';
import {shareData,bytes} from './fixtures/share-data.mjs';
const require=createRequire(new URL('../frontend/gloom-app/package.json',import.meta.url));
const {chromium}=require('playwright-core');

test('original thirteen-member owner publishes/imports through real source store; captured account and original events',async()=>{
 const temporary=await mkdtemp(join(tmpdir(),'natsum-share-'));let child,owner,browser;try{
  const workspace=join(temporary,'workspace');await mkdir(workspace);const path=join(workspace,'synthetic.md');await writeFile(path,bytes);const data=shareData(path);
  child=spawn(resolve('../../toolchains/envs/deeksuck/bin/python'),['-m','backend.tests.harness_share_fixture',join(temporary,'site')],{cwd:resolve('../deeksuck'),stdio:['ignore','pipe','pipe']});let errors='';child.stderr.on('data',chunk=>{errors+=chunk;});
  const origin=await new Promise((resolve,reject)=>{let output='';const timer=setTimeout(()=>reject(Error('Share fixture did not start: '+errors)),5000);child.stdout.on('data',chunk=>{output+=chunk;const value=output.trim();if(/^http:\/\/127\.0\.0\.1:\d+$/.test(value)){clearTimeout(timer);resolve(value);}});child.once('exit',()=>{clearTimeout(timer);reject(Error('Share fixture exited: '+errors));});});
  const account={origin,userId:'1',cookie:'fixture-user=1'},second={origin,userId:'2',cookie:'fixture-user=2'};
  for(let attempt=0;;attempt++){try{await fetch(origin+'/api/harness/shares/capabilities',{headers:{Cookie:account.cookie}});break;}catch(error){if(attempt>50)throw error;await new Promise(resolve=>setTimeout(resolve,20));}}
  let originReads=0,publishedIntegrity;const sessions=[];
  owner=createNatsumConversationShareServices({profile:temporary,workspace,readProjects:()=>[],rawOrigin:origin,resolveOrigin:async()=>{originReads++;return origin;},agentService:{conversationRowsRangeV4:async()=>({rows:data.rows,atSeq:44,atRevision:1,atLogEpoch:'synthetic-epoch',hasMore:false}),conversationFileChangesV4:async()=>({items:[{path}],state:'active'})},sessionService:{listSessions:async()=>sessions,createSession:async input=>{assert.equal(input.importedHistory.source,'sharedContext');assert.equal(input.importedHistory.provenance.projectionSha256,publishedIntegrity.projection_sha256);assert.ok(input.importedHistory.markdown.includes('Synthetic response'));sessions.push({sessionId:input.sessionId});return {session:{sessionId:input.sessionId}};}},request:async(action,body,captured)=>{
   assert.equal(action,'conversationShare');assert.ok([account.cookie,second.cookie].includes(captured?.cookie));
   const response=await fetch(origin+body.path,{method:body.method,headers:{Cookie:captured.cookie,'Content-Type':'application/json'},...(body.body?{body:JSON.stringify(body.body)}:{})});
   return Response.json({value:{status:response.status,value:await response.json()}});
  }});
  assert.deepEqual(Object.keys(owner.services.conversationShare),shareMethods);assert.equal(originReads,0);
  const service=owner.services.conversationShare,publishEvents=[],importEvents=[];
  await withLocalAccount(account,async()=>{
   const a=service.onDynamicPublishProgress('publish-operation')(frame=>publishEvents.push(frame));
   const b=service.onDynamicImportProgress('import-operation')(frame=>importEvents.push(frame));
   assert.equal(originReads,0,'subscribing to original events does not contact website metadata');
   const caps=await service.getCapabilities();assert.equal(caps.allowed_artifacts.length,8);
   const input={workspacePath:workspace,sessionId:'synthetic-native-session',selection:{kind:'all'}};
   const preflight=await service.preflight(input);assert.deepEqual(preflight.blockingIssues,[]);
   const share=await service.publish({...input,title:'Synthetic share',accessMode:'public_importable',clientRequestId:'original-publish',disclosureAcceptedAt:100},'publish-operation');assert.equal(publishEvents.at(-1).phase,'complete');
   const preview=await service.getPreview(share.share_code);assert.ok(preview.rows.some(row=>row.kind==='assistantText'&&row.text.includes('Synthetic response')));assert.ok(!JSON.stringify(preview).includes(workspace));publishedIntegrity=preview.integrity;
   browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']});
   const page=await browser.newPage();const pageErrors=[],external=[];page.on('pageerror',error=>pageErrors.push(error.message));page.on('request',request=>{if(!request.url().startsWith(origin)&&!request.url().startsWith('data:'))external.push(new URL(request.url()).origin);});
   await page.goto(origin+'/cn/share/'+share.share_code);await page.getByRole('heading',{name:'Synthetic share',exact:true}).waitFor();
   assert.equal((await page.locator('[data-share-brand]').innerText()).trim(),'Natsum');assert.ok((await page.locator('body').innerText()).includes('Synthetic response'));assert.equal(await page.locator('a[href="/natsum/?import-share='+share.share_code+'"]').count()>0,true);assert.deepEqual(pageErrors,[]);assert.deepEqual(external,[]);
   // Replay the actual website URL producer only after an original Root-style
   // listener attaches. Auth/loading/reload leaves the URL pending until commit.
   const hook=await require('esbuild').build({entryPoints:['frontend/gloom-app/packages/web/src/natsum-share-import.ts'],bundle:true,write:false,format:'iife',globalName:'NatsumShareImport',platform:'browser'});
   await page.addScriptTag({content:hook.outputFiles[0].text});
   const result=await page.evaluate(async code=>{
    history.replaceState(null,'','/natsum/?import-share='+code);
    const events=[],base=new Proxy({},{get:(_,key)=>key==='actualNativeMethod'?42:undefined});
    const platform=NatsumShareImport.withNatsumShareImportPlatform(base);
    const early=platform.onShareImport(value=>events.push(value));early();await Promise.resolve();
    const ready=platform.onShareImport(value=>events.push(value));await Promise.resolve();
    const pending=new URL(location.href).searchParams.get('import-share');ready();
    NatsumShareImport.completeNatsumShareImport('other-code');const unchanged=location.search;
    NatsumShareImport.completeNatsumShareImport(code);
    return {events,pending,unchanged,final:location.search,native:platform.actualNativeMethod};
   },share.share_code);
   assert.deepEqual(result.events,[{shareCode:share.share_code}]);assert.equal(result.pending,share.share_code);assert.ok(result.unchanged.includes(share.share_code));assert.equal(result.final,'');assert.equal(result.native,42);
   const continuation=await service.getContinuation({shareCode:share.share_code,clientRequestId:'original-continuation'});assert.equal(continuation.artifacts.length,1);
   const imported=await service.importShare({shareCode:share.share_code,clientRequestId:'original-import',targetWorkspacePath:workspace},'import-operation');assert.equal(importEvents.at(-1).phase,'complete');
   const copy=await service.getImportedConversation({workspacePath:workspace,contextId:imported.contextId});assert.deepEqual(copy.rows,preview.rows);assert.equal(copy.artifacts.length,1);assert.deepEqual(await readFile(join(workspace,copy.artifacts[0].workspaceRelativePath)),bytes);
   const listed=await service.listManagedShares({});assert.equal(listed.items.length,1);const id=listed.items[0].share_id;
   assert.equal((await service.revokeManagedShare(id)).status,'revoked');await assert.rejects(service.getPreview(share.share_code),error=>error.kind==='revoked'&&error.code===3218);
   assert.equal((await service.restoreManagedShare(id)).status,'active');await service.deleteManagedShare(id);await assert.rejects(service.getPreview(share.share_code),error=>error.kind==='not_found');
   assert.deepEqual(await readFile(path),bytes,'share deletion never removes source artifact');assert.deepEqual((await service.getImportedConversation({workspacePath:workspace,contextId:imported.contextId})).rows,preview.rows,'immutable imported copy remains after remote deletion');
   a.dispose();b.dispose();
  });
  await withLocalAccount(second,async()=>assert.deepEqual((await service.listManagedShares({})).items,[]));
  await withLocalAccount(null,()=>assert.rejects(service.getCapabilities(),error=>error.kind==='authentication_required'));
 }finally{await browser?.close();owner?.dispose();if(child){child.kill('SIGTERM');await once(child,'exit').catch(()=>{});}await rm(temporary,{recursive:true,force:true});}
});
