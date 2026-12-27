// Original DSH Connection caller over a synthetic carrier; no model or external request.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core');
const esbuild=require('../frontend/gloom-app/node_modules/esbuild');
const http=require('node:http'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
async function main(){
 const temp=await fs.mkdtemp(path.join(os.tmpdir(),'natsum-dumps-wire-')),bundle=path.join(temp,'remote.js'),report={checks:[],pageErrors:[]};
 esbuild.buildSync({stdin:{contents:"export {createNativeDumpsTransport} from './frontend/dumps-host/native-remote.ts';export {createDumpsRemoteHost} from './frontend/gloom-app/packages/web/src/natsum-dumps-remote.ts';",resolveDir:root,loader:'ts'},bundle:true,format:'iife',globalName:'DumpsRemoteContract',outfile:bundle,platform:'browser',logLevel:'silent'});
 const rawRequests=[];let finishRaw;
 const server=http.createServer(async(req,res)=>{
  if(req.url==='/remote.js'){res.setHeader('Content-Type','text/javascript');res.end(await fs.readFile(bundle));return;}
  if(req.url==='/natsum/natsum-files/v1/natsum/nativeFetch'){
   const chunks=[];for await(const chunk of req)chunks.push(chunk);
   rawRequests.push({method:req.method,headers:req.headers,body:[...Buffer.concat(chunks)]});
   if(req.headers['x-natsum-native-method']==='GET'){res.statusCode=204;res.end();return;}
   if(req.headers['content-type']==='application/json'){
    const envelope=JSON.parse(Buffer.concat(chunks).toString('utf8'));res.setHeader('Content-Type','application/json');res.end(JSON.stringify({type:'server-response',rpcId:envelope.rpcId,result:{ok:true,value:envelope.payload}}));return;
   }
   res.statusCode=202;res.setHeader('content-type','application/x-ndjson');res.setHeader('x-original-owner','native');res.write('first\n');finishRaw=()=>res.end('last\n');return;
  }
  if(req.url==='/finish-raw-fixture'){finishRaw?.();res.end('ok');return;}
  res.setHeader('Set-Cookie','raw-fixture=owner;HttpOnly;SameSite=Strict');
  res.setHeader('Content-Type','text/html');res.end('<!doctype html><script>window.__NATSUM_BASE_PATH__="/natsum/"</script><script src="/remote.js"></script>');
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));let browser;
 try{
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']});
  const page=await browser.newPage();page.on('pageerror',error=>report.pageErrors.push(error.message));
  await page.goto('http://127.0.0.1:'+server.address().port);
  const result=await page.evaluate(async()=>{
   const checks=[],controls=[],listeners=new Set();let scope='session-A',mode='json',pendingUnary,firstAck,releaseFirst,activePushes=0,maxPushes=0;
   let openAck;
   const emit=frame=>{for(const listener of [...listeners])listener(frame);};
   const control=async(method,params,_signal,sessionId)=>{
    controls.push({method,params,sessionId});
    if(method==='fetch'){
     if(mode==='raw')return{status:202,headers:[['content-type','application/octet-stream']],body:params.body??new Uint8Array()};
     const envelope=JSON.parse(params.body);
     if(mode==='pending')return new Promise(resolve=>pendingUnary=()=>resolve({status:200,headers:[['content-type','application/json']],body:new TextEncoder().encode(JSON.stringify({type:'server-response',rpcId:envelope.rpcId,result:{ok:true,value:null}}))}));
     if(mode==='multipart'){
      const form=new FormData();
      form.append('metadata',JSON.stringify({type:'server-response',rpcId:envelope.rpcId,result:{ok:true,value:{entries:[{bytes:null}]}},attachments:[{codec:'bytes',part:'bytes-1',path:['entries',0,'bytes']}]}));
      form.append('bytes-1',new Blob([new Uint8Array([0,1,128,255])]));
      const response=new Response(form);return{status:200,headers:[...response.headers],body:new Uint8Array(await response.arrayBuffer())};
     }
     return{status:200,headers:[['content-type','application/json']],body:new TextEncoder().encode(JSON.stringify({type:'server-response',rpcId:mode==='mismatch'?'wrong':envelope.rpcId,result:mode==='failure'?{ok:false,error:{code:'permission/denied',message:'native denied',details:{path:'fixture'}}}:{ok:true,value:envelope.payload}}))};
    }
    if(method==='cancel'){pendingUnary?.();return null;}
    if(method==='stream/open'){
     if(params.endpoint==='fixture/unavailable')throw Error('no export');
     if(params.endpoint==='fixture/opening')await new Promise(resolve=>openAck=resolve);
     emit({id:params.id,kind:'data',value:{initial:true,payload:params.payload}});
     if(params.endpoint==='fixture/early'){emit({id:params.id,kind:'data',value:{bytes:new Uint8Array([7,8])}});emit({id:params.id,kind:'end'});}
     if(params.endpoint==='fixture/error')emit({id:params.id,kind:'error',error:{code:'native/source_failed',message:'original source failed'}});
     return{id:params.id};
    }
    if(method==='stream/push'){
     activePushes++;maxPushes=Math.max(maxPushes,activePushes);
     if(!firstAck){firstAck=new Promise(resolve=>releaseFirst=resolve);await firstAck;}
     activePushes--;emit({id:params.id,kind:'data',value:{received:params.value}});return{accepted:true};
    }
    if(method==='stream/end'){emit({id:params.id,kind:'end'});return null;}
    if(method==='stream/cancel')return null;
    throw Error('unexpected method '+method);
   };
   const carrier=DumpsRemoteContract.createNativeDumpsTransport(control,listener=>{listeners.add(listener);return()=>listeners.delete(listener);},{sessionId:()=>scope});
   const payload={args:{last:{nested:[1,'value']},first:'named'}};
   const unary=await carrier.rpc.call('/api','futureDynamic/run',payload);
   if(JSON.stringify(unary.value)!==JSON.stringify(payload))throw Error('named payload changed');
   const request=controls.find(row=>row.method==='fetch').params;
   if(request.route!=='api/futureDynamic/run'||JSON.parse(request.body).type!=='client-request'||request.requestId!==JSON.parse(request.body).rpcId)throw Error('original envelope or cancellation request id missing');
   checks.push('original client-request, named args, dynamic endpoint and rpcId correlation');
   mode='multipart';const binary=await carrier.rpc.call('/api','fixture/bytes',{args:{}});
   if(!(binary.value.entries[0].bytes instanceof Uint8Array)||String(binary.value.entries[0].bytes)!=='0,1,128,255')throw Error('multipart attachment corrupted');
   checks.push('original multipart metadata and nested binary attachment decoder');
   mode='raw';const archive=await carrier.fetch('api/dumps-chat-import/archive?workspaceId=fixture',{method:'POST',headers:{'content-type':'application/octet-stream'},body:new Blob([new Uint8Array([80,75,0,255])])});
   if(archive.status!==202||String(new Uint8Array(await archive.arrayBuffer()))!=='80,75,0,255')throw Error('original custom binary upload changed');
   const raw=controls.at(-1).params;if(raw.route!=='api/dumps-chat-import/archive?workspaceId=fixture'||!raw.requestId)throw Error('custom route query or cancel identity missing');
   await carrier.fetch('api/fixture/read',{method:'GET'});if(controls.at(-1).params.body!==undefined)throw Error('GET gained a body');
   checks.push('original custom Connection upload retains binary bytes, query, status and cancel identity');
   mode='failure';const failure=await carrier.rpc.call('/api','fixture/denied',{});
   if(failure.ok||failure.error.code!=='permission/denied'||failure.error.details.path!=='fixture')throw Error('native permission error lost');
   mode='mismatch';let mismatch=false;try{await carrier.rpc.call('/api','fixture/wrongId',{});}catch(error){mismatch=/rpcId mismatch/.test(error.message);}
   if(!mismatch)throw Error('wrong response rpcId accepted');
   checks.push('original permission envelope and rpcId mismatch rejection');
   const early=[];for await(const value of carrier.rpc.open('/api','fixture/early',payload,new AbortController().signal))early.push(value);
   if(early.length!==2||String(early[1].bytes)!=='7,8')throw Error('early stream frames lost');
   checks.push('first frames before open ACK and binary stream values preserved');
   const duplex=[],uplink=(async function*(){yield{key:'first'};yield{key:'second'};})();
   const consume=(async()=>{for await(const value of carrier.rpc.open('/api','fixture/duplex',payload,new AbortController().signal,uplink))duplex.push(value);})();
   while(!releaseFirst)await new Promise(resolve=>setTimeout(resolve,0));
   if(controls.filter(row=>row.method==='stream/push').length!==1)throw Error('uplink ignored consumer ACK');
   releaseFirst();await consume;
   if(maxPushes!==1||duplex.filter(row=>row.received).length!==2)throw Error('duplex delivery failed');
   checks.push('duplex uplink retains named values and waits each native consumption ACK');
   let streamError;try{for await(const ignored of carrier.rpc.open('/api','fixture/error',{},new AbortController().signal))void ignored;}catch(error){streamError=error;}
   if(streamError?.code!=='native/source_failed'||streamError.message!=='original source failed')throw Error('stream source error lost');
   let refused;
   try{for await(const ignored of carrier.rpc.open('/api','fixture/unavailable',{},new AbortController().signal))void ignored;}catch(error){refused=error.message;}
   if(refused!=='no export'||controls.some(row=>row.method==='stream/cancel'))throw Error('ended and refused streams must not be cancelled');
   const abortOpening=new AbortController();
   const opening=(async()=>{try{for await(const ignored of carrier.rpc.open('/api','fixture/opening',{},abortOpening.signal))void ignored;}catch(error){return error.name;}})();
   while(!openAck)await new Promise(resolve=>setTimeout(resolve,0));
   abortOpening.abort();
   if(controls.some(row=>row.method==='stream/cancel'))throw Error('cancel was sent before open ACK');
   openAck();
   if(await opening!=='AbortError'||controls.filter(row=>row.method==='stream/cancel').length!==1)throw Error('aborted opening stream did not release once after ACK');
   checks.push('refused or ended subscriptions never cancel, abort during open waits for ACK and releases once');
   const cancelStart=controls.length;for await(const ignored of carrier.rpc.open('/api','fixture/break',{},new AbortController().signal)){void ignored;scope='session-B';break;}
   if(!controls.slice(cancelStart).some(row=>row.method==='stream/cancel')||controls.slice(cancelStart).some(row=>row.method==='cancel'))throw Error('subscription cancellation changed task');
   checks.push('original stream failure and consumer detach only releases its subscription');
   if(controls.slice(cancelStart).some(row=>row.sessionId!=='session-A'))throw Error('old stream cleanup reached a new session');
   mode='pending';const abort=new AbortController();let cancelled;
   const call=carrier.rpc.call('/api','fixture/slow',{},abort.signal).catch(error=>cancelled=error.name);
   while(!pendingUnary)await new Promise(resolve=>setTimeout(resolve,0));scope='session-C';abort.abort();await call;
   const requestId=JSON.parse(controls.filter(row=>row.method==='fetch').at(-1).params.body).rpcId;
   if(cancelled!=='AbortError'||!controls.some(row=>row.method==='cancel'&&row.params.id===requestId))throw Error('unary cancellation lost original rpcId');
   checks.push('unary abort forwards the original request id');
   if(controls.at(-1).sessionId!=='session-B')throw Error('old unary cancellation reached a new session');
   checks.push('session changes cannot retarget existing streams or unary cancellation');
   carrier.dispose();if(listeners.size)throw Error('stream listeners leaked');
   return{checks};
  });
  report.checks=result.checks;assert.equal(report.checks.length,10);
  await page.evaluate(()=>{
   const {port1,port2}=new MessageChannel();
   Object.assign(window,{NatsumNativeRemoteFactory:DumpsRemoteContract.createNativeDumpsTransport,NatsumPort:port1,fixturePort:port2});
  });
  await page.addScriptTag({path:path.join(root,'frontend/dumps-host/public/transport.js')});
  const exports=await page.evaluate(async()=>{
   const scope='natsum.dumps.v1',calls=[];
   const view=(sessionId,settingsRevision)=>fixturePort.postMessage({type:'view',scope,view:{nativeRemote:true,sessionId,settingsRevision}});
   const waitFor=async condition=>{
    const start=Date.now();
    while(!condition()){if(Date.now()-start>3000)throw Error(JSON.stringify(calls));await new Promise(resolve=>setTimeout(resolve,10));}
   };
   fixturePort.onmessage=({data})=>{
    if(data.type!=='nativeRequest')return;
    const {id,method,params,sessionId}=data;
    calls.push([method,sessionId,params.endpoint??null]);
    const methods=sessionId==='A'?[]:[{namespace:'sessionAutoResume',method:'watch'}];
    fixturePort.postMessage({scope,type:'nativeResult',id,result:{ok:true,value:method==='describe'?{methods}:{id:params.id}}});
    if(method==='stream/open')fixturePort.postMessage({scope,type:'nativeFrame',frame:{id:params.id,kind:'data',value:{sessionId}}});
   };
   view('A',1);
   await NatsumDumps.ready;
   const active=new AbortController(),frames=[];
   const follow=async endpoint=>{
    for await(const item of window.__DUMPS_TRANSPORT__.rpc.open('/api',endpoint,{},active.signal))frames.push(item);
   };
   const pending=Promise.all([follow('speech/follow'),follow('sessionAutoResume/watch')]);
   await waitFor(()=>calls.length===1);
   view('A',1);view('B',2);
   await waitFor(()=>frames.length>0);
   active.abort();await pending;
   await waitFor(()=>calls.some(c=>c[0]==='stream/cancel'));
   NatsumDumps.dispose();fixturePort.close();NatsumPort.close();
   return {calls,frames};
  });
  assert.deepEqual(exports,{calls:[['describe','A',null],['describe','B',null],['stream/open','B','sessionAutoResume/watch'],['stream/cancel','B',null]],frames:[{sessionId:'B'}]});
  report.checks.push('optional startup watchers share a live descriptor and subscribe only to the newly exported endpoint after switching');
  const raw=await page.evaluate(async()=>{
   let sessionId='raw-A';const host=DumpsRemoteContract.createDumpsRemoteHost({info:{root:'/fixture/原工作区'},getView:()=>({sessionId})},()=>{},error=>{throw error;});
   const body=new Blob([new Uint8Array([80,75,0,255])]);body.arrayBuffer=()=>{throw Error('raw upload must not materialize Blob');};
   const response=await host.fetch('api/dumps-chat-import/archive?workspaceId=fixture',{method:'POST',body,headers:{'content-type':'application/octet-stream','accept':'application/x-ndjson'}});
   sessionId='raw-B';const reader=response.body.getReader(),first=new TextDecoder().decode((await reader.read()).value);
   await fetch('/finish-raw-fixture');let tail='';for(;;){const item=await reader.read();if(item.done)break;tail+=new TextDecoder().decode(item.value);}
   const empty=await host.fetch('api/fixture/read',{method:'GET'});
   const direct=DumpsRemoteContract.createNativeDumpsTransport(()=>{throw Error('raw unary must not use the JSON/base64 control carrier');},()=>()=>{},{fetch:host.fetch});
   const rpc=await direct.rpc.call('/api','newDynamic/metadata',{args:{second:2,first:'named'}});direct.dispose();host.dispose();
   return{status:response.status,owner:response.headers.get('x-original-owner'),first,tail,empty:empty.status,rpc};
  });
  assert.deepEqual(raw,{status:202,owner:'native',first:'first\n',tail:'last\n',empty:204,rpc:{ok:true,value:{args:{second:2,first:'named'}}}});assert.equal(rawRequests.length,3);
  for(const row of rawRequests){assert.equal(row.method,'POST');assert.equal(row.headers['x-natsum-intent'],'1');assert.equal(row.headers['x-natsum-executor'],'dsh');assert.equal(decodeURIComponent(row.headers['x-natsum-workspace']),'/fixture/原工作区');assert.match(row.headers.cookie,/raw-fixture=owner/);}
  assert.deepEqual(rawRequests[0].body,[80,75,0,255]);assert.equal(decodeURIComponent(rawRequests[0].headers['x-natsum-native-session']),'raw-A');assert.equal(decodeURIComponent(rawRequests[0].headers['x-natsum-native-route']),'api/dumps-chat-import/archive?workspaceId=fixture');
  assert.deepEqual(rawRequests[1].body,[]);assert.equal(rawRequests[1].headers['x-natsum-native-method'],'GET');assert.equal(decodeURIComponent(rawRequests[1].headers['x-natsum-native-session']),'raw-B');
  report.checks.push('raw Blob upload preserves HttpOnly cookie, prefix/workspace/session/intent and streams the original response before completion');assert.deepEqual(report.pageErrors,[]);
  report.checks.push('original Connection unary RPC uses the raw HTTP Response and never enters the JSON/base64 control carrier');
  const reports=process.env.NATSUM_PROJECT_REPORT||path.join(root,'reports');
  await fs.mkdir(reports,{recursive:true});await fs.writeFile(path.join(reports,'dumps-remote-browser.json'),JSON.stringify(report,null,2)+'\n');
  console.log(JSON.stringify({passed:report.checks.length,pageErrors:report.pageErrors.length,models:0,external:0}));
 }finally{await browser?.close();await new Promise(resolve=>server.close(resolve));await fs.rm(temp,{recursive:true,force:true});}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
