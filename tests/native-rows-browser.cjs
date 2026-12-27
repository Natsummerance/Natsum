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
 const bundle=path.join(temp,'chat.js');await esbuild.build({stdin:{resolveDir:path.join(root,'frontend/gloom-app/packages'),
   contents:'export * from "./web/src/natsum-chat.ts";export * from "./ui/src/lib/promptInputTriggers.ts"'},
   bundle:true,format:'iife',globalName:'NatsumChat',platform:'browser',outfile:bundle,logLevel:'silent'});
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
   }else if(req.url.endsWith('/chat')&&stage===4&&body.model==='synthetic-model'){
    const note='正在读取🧭',thought='观察📌';
    const frames=[{kind:'reasoning',text:thought},{kind:'text',text:note},
      {kind:'tool',id:'one',name:'read_file',state:'running',input:{path:'fixture'},answerOffset:note.length,reasoningOffset:thought.length},
      {kind:'reasoning',text:'核实'},{kind:'text',text:'4'},
      {kind:'tool',id:'one',name:'native_tool',state:'succeeded',answerOffset:note.length+1,reasoningOffset:thought.length+2},
      {kind:'text',text:'2'},{kind:'done'}];
    res.setHeader('Content-Type','application/x-ndjson');for(const frame of frames)res.write(JSON.stringify(frame)+'\n');res.end();return;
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
  stage=4;
  const stream=await page.evaluate(async()=>{
   const models={canSend:()=>true,subscribeSelection:()=>()=>{},getSelection:()=>({provider:'oMLX',id:'synthetic-model'}),modelSelectionService:{applyNatsumSelection(){}}};
   const client=NatsumChat.createChat({root:'/synthetic',historyEnabled:false,modesEnabled:false,runsEnabled:false},models);
   try{
    const result=await client.chat.send('read synthetic fixture');
    for(let n=0;n<200&&client.getView().turns[0]?.state==='running';n++)await new Promise(r=>setTimeout(r,10));
    const {rows,turns}=client.getView();return {result,rows,turn:turns[0]};
   }finally{client.dispose()}
  })
  assert.equal(stream.result,'sent');assert.equal(stream.turn.state,'completedSuccess',stream.turn.error);
  assert.equal(stream.turn.tools.length,1);assert.equal(stream.turn.tools[0].name,'read_file');
  assert.deepEqual(stream.rows.slice(2).map(row=>[row.kind,row.text??row.status]),
    [['reasoning','观察📌'],['assistantText','正在读取🧭'],['toolCall','success'],['reasoning','核实'],['assistantText','42']]);
  assert.equal(calls,0);assert.deepEqual(errors,[]);
  const rows=await page.evaluate(()=>{
   const base={id:'owner-1',text:'inspect',answer:'done',reasoning:'why',model:'fixture',started:200,ended:210,state:'completedSuccess'};
   const tools=[{id:'a',name:'spawn_agent',state:'succeeded',input:JSON.stringify({agent_type:'Analyzer',message:'Inspect file'}),started:204,ended:208},
    {id:'b',name:'delegate_tasks',state:'succeeded',input:{role:'Reviewer',task:'Check result'},started:205,ended:207}];
   const project=(values)=>NatsumChat.toGloomRows([{...base,...values}]);
   const guide={inputId:'receipt',turnId:'native-turn',text:'Keep this result',timestamp:205,inputOrigin:'mobile',afterToolCount:1,delivery:'guide'}
   const launch={runId:'run',toolCallId:'launch-run',name:'calculation',scope:'project'}
   const run={...launch,status:'completed',nodes:[{kind:'ask'}],actors:[{name:'Reviewer'}]}
   const actors=[{...base,tools,text:'Internal read',answer:'37',workflowStep:{runId:'run',launch,stepId:'read'}},
    {...base,id:'owner-2',text:'Internal check',answer:'42',workflowStep:{runId:'run',stepId:'check'}}]
   const workflow=(parts,detail=run)=>NatsumChat.sessionRows({turns:parts},[detail])
   const prefix='先读🧭',middle='再审查',reason='先分析🔎',next='核实',notes=prefix+middle;
   const parts={tools:[{...tools[0],answerOffset:prefix.length,reasoningOffset:reason.length},
     {...tools[1],answerOffset:notes.length,reasoningOffset:reason.length+next.length}],
     reasoning:reason+next+'回答',answer:notes+'42'};
   const segmented={...parts,guidedInputs:[guide],compaction:{type:'compact',origin:'auto',status:'success',afterToolCount:1}};
   return {goalTexts:['read the sample','/goal existing','/compact'].map(text=>
    project({text,inputKind:'sendGoalCommand'}).find(row=>row.kind==='userInput')?.text),
    plain:project({text:'read the sample'}).find(row=>row.kind==='userInput')?.text,
    before:project({tools}),after:project({tools,compaction:{type:'compact',origin:'auto',status:'success'}}),
    segments:project(segmented),streaming:project({...segmented,answer:notes+'4',state:'running'}),
    fallback:project({...parts,answer:notes}),workflowResult:workflow([actors[0],{...actors[1],...parts}]),
    invalid:project({answer:'😀42',tools:[{...tools[0],answerOffset:1},{...tools[1],answerOffset:99}]}),
    quotedControl:[{source:{kind:'extension',pluginId:'fixture'},inputOrigin:'mobile'},
      {conversationQuotes:[{path:'x.txt',text:'quote',comment:'remark'}]}, {textAttachments:[{ref:'file',fileName:'x'}]},
      {selectedFile:'x.txt'}, {sharedContextRefs:[{kind:'shared_context_import',context_id:'ctx'}]},
      {workflowStep:{runId:'run',stepId:'read'}}].map(extra=>project({...extra,text:'/compact'})),
    workflow:workflow([...actors,{...base,id:'owner-3'}]),
    artifact:workflow(actors,{...run,artifacts:[{id:'sum',primary:true}]}),
    mismatch:workflow(actors,{...run,toolCallId:'unrelated'}),
    active:workflow([actors[0],{...actors[1],state:'running',tools:[{...tools[0],state:'running'}]}],{...run,status:'running'}),
    unowned:workflow([actors[1]]),
    direct:workflow([{...actors[0],workflowStep:{...actors[0].workflowStep,stepId:'result'}}]),
    guided:project({tools,guidedInputs:[guide,guide,{...guide,inputId:'fallback',delivery:'queue'}]}),
    branch:NatsumChat.toGloomRows([base,{...base,id:'owner-2'}]),
    middle:project({tools,compaction:{type:'compact',origin:'auto',status:'success',tokensBefore:30,tokensAfter:18,afterToolCount:1}}),
    manual:project({text:'/compact',answer:'',reasoning:'',compaction:{type:'compact',origin:'manual',status:'noop'}})};
  });
  assert.deepEqual(rows.goalTexts,['/goal read the sample','/goal existing','/goal /compact'])
  assert.equal(rows.plain,'read the sample')
  assert.deepEqual(rows.after.map(row=>row.kind),['turnHeader','userInput','timelineMarker','reasoning','toolCall','subagent','toolCall','subagent','assistantText']);
  assert(rows.after.every((row,i)=>i===0||row.createdAtSeq>rows.after[i-1].createdAtSeq));
  assert.deepEqual(rows.before.map(row=>row.rowId),rows.after.filter(row=>row.kind!=='timelineMarker').map(row=>row.rowId),'automatic compaction must not remount existing tool rows');
  assert.deepEqual(rows.after.filter(row=>row.kind==='subagent').map(row=>[row.parentToolCallId,row.subagentType,row.summaryText]),[['a','Analyzer','Inspect file'],['b','Reviewer','Check result']]);
  assert.deepEqual(rows.after.filter(row=>row.kind==='toolCall').map(row=>row.toolName),['spawn_agent','delegate_tasks']);
  assert.deepEqual(rows.manual.map(row=>row.kind),['turnHeader','timelineMarker']);assert.equal(rows.manual[1].marker.status,'noop');
  assert.deepEqual(rows.middle.map(row=>row.kind),['turnHeader','userInput','reasoning','toolCall','subagent','timelineMarker','toolCall','subagent','assistantText'])
  assert.deepEqual(rows.middle[5].marker,{type:'compact',origin:'auto',status:'success',tokensBefore:30,tokensAfter:18})
  assert.deepEqual(rows.before.map(row=>row.rowId),rows.middle.filter(row=>row.kind!=='timelineMarker').map(row=>row.rowId))
  const guideRows=rows.guided.filter(row=>row.kind==='userInput'&&row.guided)
  assert.deepEqual(guideRows.map(row=>[row.text,row.createdAt,row.inputOrigin,row.sourceCommandId]),
    [['Keep this result',205,'mobile','receipt']])
  assert.equal(rows.guided.indexOf(guideRows[0]),5)
  assert(rows.guided.every((row,i)=>i===0||row.createdAtSeq>rows.guided[i-1].createdAtSeq))
  assert.deepEqual(rows.branch.filter(row=>row.actions?.canRetry).map(row=>row.entityId),['owner-2'])
  assert.deepEqual(rows.branch.filter(row=>row.actions?.canEdit).map(row=>row.entityId),['owner-2'])
  assert.deepEqual(rows.branch.filter(row=>row.actions?.canFork).map(row=>row.entityId),['owner-1','owner-2'])
  assert.deepEqual(rows.workflow.filter(row=>row.kind==='userInput').map(row=>row.text),['inspect'])
  assert.deepEqual(rows.workflow.filter(row=>row.kind==='assistantText').map(row=>[row.entityId,row.text]),[['owner-2','42'],['owner-3','done']])
  assert.deepEqual(rows.workflow.filter(row=>row.workflowLaunch).map(row=>row.workflowLaunch.runId),['run'])
  assert.deepEqual(rows.artifact.map(row=>row.kind),['turnHeader'])
  assert.deepEqual(rows.mismatch.filter(row=>row.kind==='userInput').map(row=>row.text),['Internal read','Internal check'])
  assert.deepEqual(rows.unowned.filter(row=>row.kind==='userInput').map(row=>row.text),['Internal check'])
  assert.deepEqual(rows.active.map(row=>row.kind),['turnHeader','toolCall','subagent'])
  assert.equal(rows.active[1].status,'running')
  assert.equal(rows.direct.at(-1).text,'37')
  assert.deepEqual(rows.segments.map(row=>row.kind),['turnHeader','userInput','reasoning','assistantText','toolCall','subagent',
    'timelineMarker','userInput','reasoning','assistantText','toolCall','subagent','reasoning','assistantText']);
  assert.deepEqual(rows.segments.filter(row=>row.text).map(row=>row.text),['inspect','先分析🔎','先读🧭','Keep this result','核实','再审查','回答','42']);
  assert.deepEqual(rows.segments.map(row=>row.rowId),rows.streaming.map(row=>row.rowId));
  assert(rows.segments.every((row,i)=>i===0||row.createdAtSeq>rows.segments[i-1].createdAtSeq));
  assert.deepEqual(rows.segments.filter(row=>row.actions?.canFork||row.actions?.canRetry).map(row=>row.text),['42']);
  assert.deepEqual(rows.workflowResult.filter(row=>row.kind==='assistantText').map(row=>row.text),['42']);
  assert.deepEqual(rows.fallback.filter(row=>row.kind==='assistantText').map(row=>row.text),['先读🧭','再审查']);
  assert.equal(rows.fallback.at(-1).actions.canFork,true);
  assert.deepEqual(rows.invalid.filter(row=>row.kind==='assistantText').map(row=>row.text),['😀42']);
  assert(rows.quotedControl.every(group=>group[1].kind==='userInput'&&group[1].text==='/compact'&&!group.some(row=>row.kind==='timelineMarker')));
  assert.deepEqual(rows.quotedControl[0][1].source,{kind:'extension',pluginId:'fixture'});
  assert.equal(rows.quotedControl[0][1].inputOrigin,'mobile');
  assert.deepEqual(rows.quotedControl[1][1].conversationQuotes,[{path:'x.txt',text:'quote',comment:'remark'}]);
  const triggers=await page.evaluate(()=>{
   const {extractActivePromptInputTrigger:parse,replaceActivePromptInputToken:replace}=NatsumChat
   return {active:['/skill:workspace/','/skill:workspace/group/a-b','hello /skill:owner/name'].map(parse),
     paths:['/tmp/path','https://site/test','/skill:https://site','/skill:owner//name','text/skill:owner/name','@tmp/name'].map(parse),
     edited:replace('/skill:owner','/name后文',{trigger:'/',value:'skill:owner/name'})}
  })
  assert.deepEqual(triggers.active.map(item=>item.query),['skill:workspace/','skill:workspace/group/a-b','skill:owner/name'])
  assert(triggers.paths.every(value=>value===null))
  assert.equal(triggers.edited.text,'/skill:owner/name 后文')
  console.log(JSON.stringify({ok:true,checks:51,modelCalls:calls}));
 }finally{await browser?.close();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));await fs.rm(temp,{recursive:true,force:true});}
}main().catch(error=>{console.error(error);process.exitCode=1;});
