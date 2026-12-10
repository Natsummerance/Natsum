// Four original factories against owned published HTTP data, never Gloom/cloud.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {once} from 'node:events';
import {createHash} from 'node:crypto';
import {createRequire} from 'node:module';
import {mkdtemp,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {createNatsumClientContentServices} from '../backend/natsum-core/src/client-content.mjs';
import {withLocalAccount} from '../backend/natsum-core/src/local-dispatch.mjs';
const require=createRequire(new URL('../frontend/gloom-app/package.json',import.meta.url));

test('original config/scenes/marketing/cloud owners read real publications, isolate identities and validate/hash/lease assets',async()=>{
 const profile=await mkdtemp(join(tmpdir(),'natsum-client-content-')),png=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aWQ0AAAAASUVORK5CYII=','base64');
 const archive=new(require('yazl').ZipFile)();archive.addBuffer(Buffer.from('<!doctype html><h1>Synthetic published bundle</h1><script src="./runtime.js"></script>'),'index.html');archive.addBuffer(Buffer.from('parent.postMessage({kind:"synthetic-content-sandbox"},"*")'),'runtime.js');archive.end();
 const chunks=[];for await(const chunk of archive.outputStream)chunks.push(chunk);const zip=Buffer.concat(chunks);
 const media=new Map([png,zip].map(bytes=>[createHash('sha256').update(bytes).digest('hex'),bytes])),[imageHash,zipHash]=media.keys();
 let origin,visual='image',bad=false,owner,browser,originReads=0;const calls=[],resourceCookies=[];
 const asset=hash=>({src:origin+'/api/harness/client/assets/'+hash,sha256:hash});
 const server=createServer(async(req,res)=>{
  if(req.url==='/viewer'){
   res.setHeader('content-type','text/html');res.setHeader('content-security-policy',"default-src 'self'; script-src 'unsafe-inline'; frame-src 'self'");res.setHeader('set-cookie','synthetic_content_session=owned; HttpOnly; SameSite=Strict');
   res.end('<!doctype html><script>window.sandboxMessage=new Promise(resolve=>addEventListener("message",event=>{if(event.data?.kind==="synthetic-content-sandbox")resolve({origin:event.origin})}));</script>');return;
  }
  if(req.url.startsWith('/natsum-files/v1/natsum/content/')){
   resourceCookies.push(req.headers.cookie??null);const parts=req.url.slice('/natsum-files/v1/natsum/content/'.length).split('/');
   try{const target=owner.resolveContentLease({leaseId:parts.shift(),path:parts.map(decodeURIComponent).join('/')});const upstream=await originalFetch(target.url);res.writeHead(upstream.status,Object.fromEntries(upstream.headers));for await(const chunk of upstream.body)res.write(chunk);res.end();}catch{res.writeHead(404).end();}return;
  }
  if(req.url.startsWith('/api/harness/client/assets/')){const bytes=media.get(req.url.split('/').at(-1));if(!bytes){res.writeHead(404).end();return;}res.end(bytes);return;}
  const path=req.url.split('?')[0];let value;
  if(path.endsWith('/configs'))value={code:0,data:{configs:{clientConfigRefreshIntervalSeconds:60,pluginStoreOrder:{code:{categoryOrder:['synthetic']}},uiPluginRecommendations:[{pluginId:'fixture@local',surfaceId:'fixture-surface'}]}}};
  else if(path.endsWith('/scenes'))value={code:0,msg:'OK',data:[{namespace:'fixture',scene:'synthetic',options:{}}]};
  else if(path.endsWith('/marketing/touch'))value={code:0,data:{server_time:Math.floor(Date.now()/1000),language:'zh-CN',deliveries:[{campaign_id:'synthetic',priority:1,resource_position:'popup',popup:{title:{format:'plaintext',content:'Source-owned notice'},description:{format:'plaintext',content:'Synthetic only'},buttons:[],hero:visual==='image'?{type:'image',image:{default:bad?{...asset(imageHash),src:'https://unapproved.invalid/image.png'}:asset(imageHash)}}:{type:'bundle',bundle:{bundle:asset(zipHash),entry:'index.html'}}}}]}};
  else if(path.endsWith('/marketing/touch/action'))value={code:0};else{res.writeHead(404).end();return;}
  res.setHeader('content-type','application/json');res.end(JSON.stringify(value));
 });server.listen(0,'127.0.0.1');await once(server,'listening');origin='http://127.0.0.1:'+server.address().port;
 const originalFetch=globalThis.fetch;globalThis.fetch=(input,options)=>{assert.equal(new URL(input instanceof Request?input.url:String(input)).origin,origin,'no Gloom/CDN or unrelated fetch');return originalFetch(input,options);};
 try{
  owner=await createNatsumClientContentServices({profile,appVersion:'synthetic-version',resolveOrigin:async()=>{originReads++;return origin;},mapContentLease:({leaseId,entry})=>'natsum-files/v1/natsum/content/'+leaseId+'/'+entry,request:async(action,body,account,_workspace,signal)=>{
   assert.equal(action,'clientContent');assert(!('authorization'in body.headers));calls.push({path:body.path,account});
   const response=await fetch(origin+body.path,{method:body.method,headers:body.headers,...(body.body?{body:JSON.stringify(body.body)}:{}),signal});
   return Response.json({value:await response.json()},{status:response.status});
  }});
  assert.deepEqual(Object.fromEntries(Object.entries(owner.services).map(([key,value])=>[key,Object.keys(value)])),{clientConfig:['getSnapshot'],clientScenes:['list'],marketingTouch:['query','report'],cloudContent:['readPublishedMedia','prepare','release']});
  assert.equal(originReads,0,'owner assembly/description does not request website metadata');assert.equal(calls.length,0);
  const accountA={origin,userId:1,cookie:'natsum_deeksuck_session='+'A'.repeat(43)},accountB={origin,userId:2,cookie:'natsum_deeksuck_session='+'B'.repeat(43)};
  const run=(account,fn)=>withLocalAccount(account,fn);
  await run(accountA,async()=>{const first=await owner.services.clientConfig.getSnapshot();assert.deepEqual(first.pluginStoreOrder.code.categoryOrder,['synthetic']);assert.equal(first.uiPluginRecommendations.length,1);await owner.services.clientConfig.getSnapshot();assert.equal((await owner.services.clientScenes.list()).data[0].scene,'synthetic');});
  await run(accountB,()=>owner.services.clientConfig.getSnapshot());assert.equal(calls.filter(row=>row.path.startsWith('/api/harness/client/configs')).length,2);assert.equal(calls[0].account,accountA);assert(calls.some(row=>row.account===accountB));
  const snapshot=await run(accountA,()=>owner.services.marketingTouch.query({locale:'zh-CN'}));assert.equal(snapshot.deliveries.length,1);
  const encoded=await run(accountA,()=>owner.services.cloudContent.readPublishedMedia({asset:asset(imageHash),kind:'image'}));assert.equal(encoded,'data:image/png;base64,'+png.toString('base64'));
  await assert.rejects(run(accountB,()=>owner.services.marketingTouch.report({locale:'zh-CN',scope:snapshot.scope,campaignId:'synthetic',actionType:'confirm'})),/marketing_identity_changed/);
  await run(accountA,()=>owner.services.marketingTouch.report({locale:'zh-CN',scope:snapshot.scope,campaignId:'synthetic',actionType:'confirm'}));
  visual='bundle';await run(accountA,()=>owner.services.marketingTouch.query({locale:'zh-CN'}));
  const bundle={format:'zip',url:asset(zipHash).src,sha256:zipHash,entry:'index.html',sizeBytes:zip.length};
  const prepared=await run(accountA,()=>owner.services.cloudContent.prepare({bundle}));
  // The original sandbox listener is another owned loopback port, not a remote
  // publication fetch, so read it through the saved underlying HTTP function.
  const resolved=owner.resolveContentLease({leaseId:prepared.leaseId,path:'index.html'});const page=await originalFetch(resolved.url);assert.match(await page.text(),/Synthetic published bundle/);assert.match(page.headers.get('content-security-policy'),/sandbox allow-scripts/);
  assert.throws(()=>owner.resolveContentLease({leaseId:prepared.leaseId,path:'../private'}),/bundle_path/);
  const {chromium}=require('playwright-core');browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']});const tab=await browser.newPage();await tab.goto(origin+'/viewer');
  const rendered=await tab.evaluate(async url=>{const frame=document.createElement('iframe');frame.sandbox='allow-scripts';frame.src=url;document.body.append(frame);return await Promise.race([window.sandboxMessage,new Promise((_,reject)=>setTimeout(()=>reject(Error('original sandbox resources did not load')),3000))]);},prepared.url);
  assert.equal(rendered.origin,'null');assert(resourceCookies.length>=2);assert(resourceCookies.some(cookie=>cookie===null),'opaque sandbox subresources load via active public-content capability without authentication Cookie');
  await run(accountA,()=>owner.services.cloudContent.release({leaseId:prepared.leaseId}));assert.throws(()=>owner.resolveContentLease({leaseId:prepared.leaseId,path:'index.html'}),/unavailable/);assert.equal((await originalFetch(origin+'/'+prepared.url)).status,404);
  bad=true;visual='image';await assert.rejects(run(accountA,()=>owner.services.marketingTouch.query({locale:'zh-CN'})),/configured DeekSuck origin/);
 }finally{await browser?.close();globalThis.fetch=originalFetch;await owner?.dispose();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await rm(profile,{recursive:true,force:true});}
});
