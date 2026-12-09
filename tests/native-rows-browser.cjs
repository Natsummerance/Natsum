// Real chat controller/cache with synthetic native ledger rows, no model calls.
const {chromium}=require('../frontend/gloom-app/node_modules/playwright-core');
const esbuild=require('../frontend/gloom-app/node_modules/esbuild');
const fs=require('node:fs/promises'),path=require('node:path'),os=require('node:os'),http=require('node:http'),assert=require('node:assert/strict');
async function main(){
 const root=path.resolve(__dirname,'..'),temp=await fs.mkdtemp(path.join(os.tmpdir(),'natsum-native-rows-'));let browser,stage=1,calls=0;
 const native=[{rowId:41,createdAtSeq:41,createdAt:100,turnId:'original-native-turn',kind:'assistantText',assistantResponseId:'original-assistant',text:'Assistant first, no user',state:'complete'},
  {rowId:42,createdAtSeq:42,createdAt:101,turnId:'original-native-turn',kind:'sharedContext',text:'Original shared context',artifacts:[{id:'original-artifact',type:'file',name:'synthetic.txt'}]}];
 const turn=(id,text)=>({id,text,answer:'Host '+text,reasoning:'',model:'synthetic-model',provider:'oMLX',started:200,ended:210,state:'completedSuccess'});
 const history=()=>stage===1?{id:'native-only',turns:[],nativeRows:native,nativeImport:{source:'zcode',provenance:'synthetic',observedAt:102,coveredRequestIds:[],observedHistoryRevision:7}}:
  {id:'native-only',turns:[turn('covered-request','covered user'),turn('live-request','live user')],nativeRows:stage===2?native:[...native,{...native[0],rowId:43,createdAtSeq:43,turnId:'actual-native-next-turn',text:'Host live user'}],nativeImport:{source:'zcode',provenance:'synthetic',observedAt:103,coveredRequestIds:stage===2?['covered-request']:['covered-request','live-request'],observedHistoryRevision:7}};
 const bundle=path.join(temp,'chat.js');await esbuild.build({entryPoints:[path.join(root,'frontend/gloom-app/packages/web/src/natsum-chat.ts')],bundle:true,format:'iife',globalName:'NatsumChat',platform:'browser',outfile:bundle,logLevel:'silent'});
 const server=http.createServer(async(req,res)=>{
  if(req.url==='/chat.js'){res.setHeader('Content-Type','text/javascript');res.end(await fs.readFile(bundle));return;}
  if(req.url.startsWith('/natsum-files/')){
   let text='';for await(const chunk of req)text+=chunk;const body=JSON.parse(text);let value;
   if(req.url.endsWith('/history')){
    if(body.op==='load')value=body.sessionId==='native-only'?history():{id:body.sessionId,turns:[]};
    else value={sessions:[{id:'native-only',title:'Real native summary',createdAt:100,updatedAt:210,turnCount:0},{id:'other',title:'Other',createdAt:1,updatedAt:2,turnCount:0}],hasMore:false};
   }else if(req.url.endsWith('/runs'))value={runs:[],pendingApprovals:[],pendingQuestions:[],historyRevision:stage};
   else if(req.url.endsWith('/gloom')){
    if(body.method==='readTree')value={projects:[{id:'project',hostId:'local',roots:[{rootPath:'/synthetic'}]}],tasks:[]};
    else if(body.method==='readProjects')value=[{id:'project',hostId:'local',roots:[{rootPath:'/synthetic'}]}];else value=[];
   }else if(req.url.endsWith('/chat')){calls++;res.statusCode=500;value={};}else {res.statusCode=404;value={};}
   res.setHeader('Content-Type','application/json');res.end(JSON.stringify({value}));return;
  }
  res.setHeader('Content-Type','text/html');res.end('<!doctype html><script src="/chat.js"></script>');
 });await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
 try{
  browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true,args:['--disable-background-networking','--no-proxy-server']});
  const page=await browser.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));await page.goto('http://127.0.0.1:'+server.address().port);
  const first=await page.evaluate(async()=>{
   const models={canSend:()=>true,subscribeSelection:()=>()=>{},getSelection:()=>({provider:'oMLX',id:'synthetic-model'}),modelSelectionService:{applyNatsumSelection(){}}};
   window.controller=NatsumChat.createChat({root:'/synthetic',historyEnabled:true,modesEnabled:false,runsEnabled:true},models);
   await controller.refreshSessions();await controller.openSharedSession('native-only');
   const view=controller.getView(),tree=await controller.projectService.readTree(),search=await controller.searchSharedSessions('Assistant');
   return {rows:view.rows,turns:view.turns,tree,search};
  });assert.deepEqual(first.rows,native);assert.equal(first.turns.length,0);assert(first.tree.tasks.some(row=>row.taskId==='native-only'));assert(first.search.some(row=>row.id==='native-only'));
  stage=2;const second=await page.evaluate(async()=>{await controller.openSharedSession('other');await controller.openSharedSession('native-only');return controller.getView();});
  assert.deepEqual(second.rows.slice(0,2),native);assert.equal(second.turns.length,2);assert.deepEqual(second.rows.filter(row=>row.kind==='userInput').map(row=>row.text),['live user']);assert.equal(new Set(second.rows.map(row=>row.rowId)).size,second.rows.length);
  stage=3;const third=await page.evaluate(async()=>{await controller.refreshSessions();const view=controller.getView();controller.dispose();return view;});
  assert.equal(third.rows.length,3);assert.equal(third.rows[2].rowId,43);assert.equal(third.rows[2].turnId,'actual-native-next-turn');assert.equal(third.turns.length,2);assert.equal(calls,0);assert.deepEqual(errors,[]);
  console.log(JSON.stringify({ok:true,checks:4,modelCalls:calls}));
 }finally{await browser?.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await fs.rm(temp,{recursive:true,force:true});}
}main().catch(error=>{console.error(error);process.exitCode=1;});
