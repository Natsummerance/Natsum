// Complete original Accessor transport contract; integration failure is intentional, never a business-success claim.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core');
const esbuild=require('../frontend/gloom-app/node_modules/esbuild');
const http=require('node:http'),fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
async function main(){
 const temp=await fs.mkdtemp(path.join(os.tmpdir(),'natsum-full-accessor-')),bundle=path.join(temp,'proxy.js');
 const contracts=JSON.parse(await fs.readFile(path.join(root,'docs/service-interface-coverage.json'),'utf8')).services.map(service=>({name:service.name,members:service.members.map(({name,kind})=>({name,kind}))}));
 esbuild.buildSync({stdin:{contents:"export{createNatsumServiceBridge}from'./frontend/gloom-app/packages/web/src/natsum-service-channel.ts';export{createNatsumFullServiceProxy}from'./frontend/gloom-app/packages/web/src/natsum-full-service-proxy.ts';export{natsumServiceSlots}from'./frontend/gloom-app/packages/web/src/natsum-service-slots.ts';",resolveDir:root,loader:'ts'},bundle:true,platform:'browser',format:'iife',globalName:'FullAccessorContract',outfile:bundle,logLevel:'silent'});
 const server=http.createServer(async(req,res)=>{if(req.url==='/proxy.js'){res.setHeader('Content-Type','text/javascript');res.end(await fs.readFile(bundle));}else{res.setHeader('Content-Type','text/html');res.end('<!doctype html><script src="/proxy.js"></script>');}});
 await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));let browser;
 try{
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']});const page=await browser.newPage();await page.goto('http://127.0.0.1:'+server.address().port);
  const result=await page.evaluate(async contracts=>{
   const sent=[],errors=[];let preserved=0;
   const native=FullAccessorContract.createNatsumServiceBridge({onError:error=>errors.push({code:error.code,status:error.status}),request:async(_action,body)=>{
    sent.push(body);return Response.json({error:{code:'integration_missing',message:'Synthetic owner is deliberately not mounted'}},{status:501});
   }});
   const own=contracts.find(row=>row.name==='usageStatsService').members.find(row=>row.kind==='method').name;
   const services=FullAccessorContract.createNatsumFullServiceProxy(native,{usageStatsService:{[own]:async()=>{preserved++;return{owner:'existing'};}}});
   if(Object.keys(services).length!==Object.keys(FullAccessorContract.natsumServiceSlots).length)throw Error('Accessor enumeration lost slots');
   let methods=0,events=0;
   for(const contract of contracts){
    const service=services[contract.name];if(!service)throw Error('Missing slot '+contract.name);
    if(contract.name==='windowProjectDirectory')continue;
    for(const member of contract.members){
     if(typeof service[member.name]!=='function')throw Error('Missing original member '+contract.name+'.'+member.name);
     if(member.kind==='event'){
      const event=member.name.startsWith('onDynamic')?service[member.name]({synthetic:true}):service[member.name];
      event(()=>{throw Error('Missing owner must not deliver a successful event');});events++;
     }else if(member.kind==='method'){
      try{const value=await service[member.name]({synthetic:true});if(contract.name!=='usageStatsService'||member.name!==own||value.owner!=='existing')throw Error('Missing owner returned fake success');}
      catch(error){if(error.code!=='integration_missing'||error.status!==501)throw error;}methods++;
     }
    }
   }
   // This business call must leave the same-service event ACK barrier with a real error.
   try{await services.voiceInputService.start({attemptId:'fixture',language:'zh-CN'});}catch(error){if(error.code!=='integration_missing')throw error;}
   if(services.windowProjectDirectory.projectService!==services.projectService||services.windowProjectDirectory.remoteProjectService!==services.remoteProjectService)throw Error('Project Directory lost shared owner identity');
   if(typeof services.windowProjectDirectory.changesService.onDidChange!=='function')throw Error('Missing Directory change event');
   native.dispose();return{slots:Object.keys(FullAccessorContract.natsumServiceSlots).length,methods,events,preserved,eventErrors:errors.length,
    subscribeCalls:sent.filter(row=>row.service==='events'&&row.method==='subscribe').length,businessCalls:sent.filter(row=>row.service!=='events').length};
  },contracts);
  assert.equal(result.slots,contracts.length);assert.equal(result.methods,689);assert.equal(result.events,65);assert.equal(result.preserved,1);assert.equal(result.subscribeCalls,65);assert.equal(result.eventErrors,65);assert.equal(result.businessCalls,689);
  await fs.writeFile(path.join(root,'reports/full-service-proxy-browser.json'),JSON.stringify({transportOnly:true,...result,models:0,external:0},null,2)+'\n');console.log(JSON.stringify(result));
 }finally{await browser?.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await fs.rm(temp,{recursive:true,force:true});}
}
main().catch(error=>{console.error(error);process.exitCode=1;});
