// Wire contract of the original ProxyChannel: methods, dynamic events, ACKs and bytes.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core');
const esbuild=require('../frontend/gloom-app/node_modules/esbuild');
const http=require('node:http'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
async function main(){
 const temp=await fs.mkdtemp(path.join(os.tmpdir(),'natsum-service-channel-')),report={checks:[],errors:[],subscriptions:[],unsubscribed:[],after:[]};
 const bundle=path.join(temp,'channel.js');esbuild.buildSync({entryPoints:[path.join(root,'frontend/gloom-app/packages/web/src/natsum-service-channel.ts')],bundle:true,format:'iife',globalName:'NatsumServiceContract',outfile:bundle,platform:'browser',logLevel:'silent'});
 let polls=0,subscription,subscribeRetries=0;
 const server=http.createServer(async(req,res)=>{
  if(req.url==='/channel.js'){res.setHeader('Content-Type','text/javascript');res.end(await fs.readFile(bundle));return;}
  if(req.url.startsWith('/natsum-files/')){
   let raw='';for await(const chunk of req)raw+=chunk;
   const body=JSON.parse(raw),arg=body.args?.[0];
   assert.equal(req.headers['x-natsum-workspace'],encodeURIComponent('/synthetic/工作区'));
   assert.equal(req.headers['x-natsum-intent'],'1');
   res.setHeader('Content-Type','application/json');let value;
   if(body.service==='fixture'&&body.method==='roundtrip'){assert.deepEqual(arg,{nested:{bytes:{__natsumBytes:'AAH/'}}});value={nested:[{__natsumBytes:'AAH/'}]};}
   else if(body.service==='fixture'&&body.method==='fail'){res.statusCode=503;res.end(JSON.stringify({error:{message:'synthetic service failure'}}));return;}
   else if(body.method==='subscribe'){
    const existing=report.subscriptions.find(row=>row.id===arg.id);
    if(existing){assert.deepEqual(existing,arg);subscribeRetries++;}
    else {subscription=arg;report.subscriptions.push(arg);}
    if(report.subscriptions.length===1&&!existing){res.statusCode=503;res.end(JSON.stringify({error:{message:'synthetic subscribe response lost'}}));return;}
    value={id:arg.id,cursor:0};
   }
   else if(body.method==='poll'){
    polls++;report.after.push(arg.after);
    if(report.subscriptions.find(row=>row.id===arg.id)?.event==='onDidOverflow')value={events:[],cursor:arg.after,closed:true,error:{code:'service_event_overflow',message:'synthetic overflow: reconnect; native task remains running'}};
    else if(polls===1){res.statusCode=503;res.end(JSON.stringify({error:{message:'synthetic reconnect'}}));return;}
    // Intentionally replay seq=1 to verify client duplicate exclusion on reconnect.
    else value={events:polls===2?[{sequence:1,value:'first'},{sequence:2,value:{bytes:{__natsumBytes:'AgM='}}}]:[{sequence:1,value:'first'},{sequence:3,value:'last'}],cursor:polls===2?2:3,closed:false};
   }else if(body.method==='unsubscribe'){report.unsubscribed.push(arg.id);value={closed:true};}
   else {res.statusCode=400;res.end(JSON.stringify({error:{message:'unexpected fixture operation'}}));return;}
   res.end(JSON.stringify({value}));return;
  }
  res.setHeader('Content-Type','text/html');res.end('<!doctype html><script src="/channel.js"></script>');
 });
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));let browser;
 try{
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']});
  const page=await browser.newPage();page.on('pageerror',error=>report.errors.push(error.message));
  await page.goto('http://127.0.0.1:'+server.address().port+'/?workspace='+encodeURIComponent('/synthetic/工作区'));
  const result=await page.evaluate(async()=>{
   const errors=[],received=[];const bridge=NatsumServiceContract.createNatsumServiceBridge({onError:error=>errors.push(error.message)}),service=bridge.service('fixture');
   const response=await service.roundtrip({nested:{bytes:new Uint8Array([0,1,255])}});
   let failure;try{await service.fail()}catch(error){failure=error.message;}
   const done=new Promise((resolve,reject)=>{const timeout=setTimeout(()=>reject(Error('event timeout')),7000);service.onDynamicOutput('native-terminal')(value=>{received.push(value);if(value==='last'){clearTimeout(timeout);resolve();}});});
   await done;bridge.dispose();
   let completeOverflow;const overflow=new Promise(resolve=>completeOverflow=resolve);
   const interrupted=NatsumServiceContract.createNatsumServiceBridge({onError:error=>{errors.push(error.message);completeOverflow();}});
   interrupted.service('fixture').onDidOverflow(()=>{throw Error('overflow must not deliver successful events');});
   await overflow;interrupted.dispose();await new Promise(resolve=>setTimeout(resolve,100));
   let release,registered=false,businessCalls=0,snapshotQueued=false,gotSnapshot;
   const gate=new Promise(resolve=>release=resolve),snapshot=new Promise(resolve=>gotSnapshot=resolve);
   const ordered=NatsumServiceContract.createNatsumServiceBridge({request:async(_action,params)=>{
    if(params.service==='events'){
     const target=params.args[0];
     if(params.method==='subscribe'){await gate;registered=true;return Response.json({value:{id:target.id,cursor:0}});}
     if(params.method==='unsubscribe')return Response.json({value:{closed:true}});
     return Response.json({value:{events:snapshotQueued&&target.after===0?[{sequence:1,value:'initial snapshot'}]:[],cursor:snapshotQueued?1:0,closed:false}});
    }
    businessCalls++;if(!registered)throw Error('business request overtook listener registration');snapshotQueued=true;return Response.json({value:{subscribed:true}});
   }}),orderedService=ordered.service('agent');
   orderedService.onDidIndex(value=>gotSnapshot(value));
   const business=orderedService.emitInitialSnapshot(),beforeAck=businessCalls;
   release();await business;const firstSnapshot=await snapshot;ordered.dispose();
   let releasePending,pendingCalls=0;const pendingGate=new Promise(resolve=>releasePending=resolve);
   const pending=NatsumServiceContract.createNatsumServiceBridge({request:async(_action,params)=>{
    if(params.service==='events'&&params.method==='subscribe'){await pendingGate;return Response.json({value:{id:params.args[0].id,cursor:0}});}
    if(params.service!=='events')pendingCalls++;
    return Response.json({value:{closed:true}});
   }}),pendingService=pending.service('session');
   pendingService.onDidChange(()=>{});const stopped=pendingService.initialize().then(()=>'',error=>error.message);pending.dispose();releasePending();const closedError=await stopped;
   const routed=[],scoped=NatsumServiceContract.createNatsumServiceBridge({workspacePath:()=>'/fixture/current',executor:()=> 'dsh',request:async(_action,params)=>{routed.push(params);return Response.json({value:params.method==='subscribe'?{id:params.args[0].id,cursor:0}:params.method==='poll'?{events:[],cursor:0,closed:false}:null});}});
   await scoped.service('terminal').create({cols:80,rows:24});await scoped.service('terminal').create({cwd:'/fixture/explicit'});
   await scoped.service('nativeRemote').fetch({sessionId:'test',route:'api/a/b'});
   await scoped.service('pluginManagement').listPlugins({workspacePath:'/fixture/current'});
   scoped.service('pluginManagement').onDidChange(()=>{});await scoped.service('pluginManagement').listPlugins({});scoped.dispose();
   return {bytes:[...response.nested[0]],received:received.map(value=>value?.bytes?{bytes:[...value.bytes]}:value),errors,failure,routed,ordering:{beforeAck,businessCalls,firstSnapshot,pendingCalls,closedError}};
  });
  assert.deepEqual(result.bytes,[0,1,255]);assert.equal(result.failure,'synthetic service failure');
  assert.deepEqual(result.received,['first',{bytes:[2,3]},'last']);assert.deepEqual(result.errors,['synthetic subscribe response lost','synthetic overflow: reconnect; native task remains running']);assert.equal(subscribeRetries,1);
  subscription=report.subscriptions[0];assert.equal(subscription.service,'fixture');assert.equal(subscription.event,'onDynamicOutput');assert.equal(subscription.arg,'native-terminal');assert.deepEqual(report.unsubscribed,report.subscriptions.map(row=>row.id));assert(report.after.includes(2));assert.deepEqual(report.errors,[]);
  assert.deepEqual(result.ordering,{beforeAck:0,businessCalls:1,firstSnapshot:'initial snapshot',pendingCalls:0,closedError:'服务连接已关闭'});
  assert.equal(result.routed[0].args[0].cwd,'/fixture/current');assert.equal(result.routed[1].args[0].cwd,'/fixture/explicit');
  assert(result.routed.filter(row=>row.service==='nativeRemote'||row.service==='pluginManagement'||row.service==='events').every(row=>row.executor==='dsh'));
  report.checks.push('global terminal create defaults to the active workspace and preserves explicit cwd','nativeRemote and pluginManagement ordinary calls and event controls retain the selected executor');
  report.checks.push('original ProxyChannel methods forward nested Uint8Array both ways with workspace and intent headers','real service errors remain errors','lost subscribe response retries the same identity without creating another producer','dynamic event argument survives subscribe; polling reconnect excludes duplicate sequences and decodes bytes','dispose unsubscribes own subscription; no native task cancellation','explicit server overflow is reported as an error, stops the subscription and delivers no successful event','business requests await same-service listener ACK and retain the immediate initial snapshot without test delay','dispose releases pending listener registrations and prevents queued business requests');report.ok=true;
 }finally{
  if(browser)await browser.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await fs.rm(temp,{recursive:true,force:true});
  await fs.writeFile(path.join(root,'reports/service-channel-browser.json'),JSON.stringify(report,null,2)+'\n');
 }
 process.stdout.write(JSON.stringify({ok:report.ok,checks:report.checks,errors:report.errors})+'\n');
}
main().catch(error=>{console.error(error);process.exitCode=1;});
