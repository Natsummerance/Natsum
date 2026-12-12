// Durable run/event adapter over the existing NatsumStore, not a second agent loop.
import {createInterface} from 'node:readline';
import {createHash,randomUUID} from 'node:crypto';
import {ConversationHistory} from './history.mjs';
const history=new ConversationHistory(process.argv[2]),store=history.store;
store.db.exec('CREATE TABLE IF NOT EXISTS natsum_pending_queue (workspace TEXT PRIMARY KEY, body TEXT NOT NULL)');
const uuid=()=>randomUUID();
const digest=value=>createHash('sha256').update(value).digest('hex');
function frames(job){
 const result=[];let after=0;
 while(true){const page=store.listEvents(job.sessionId,{after,limit:10000});
  for(const e of page)if(e.jobId===job.jobId && e.data?.frame)result.push({...e.data.frame,sequence:e.sequence,seq:e.sequence});
  if(page.length<10000)return result;after=page.at(-1).sequence;
 }
}
function jobs(workspace){
 const all=[];
 for(let offset=0;;offset+=1000){
  const sessions=store.listSessions({workspace,limit:1000,offset});
  for(const session of sessions)for(let jobOffset=0;;jobOffset+=1000){const page=store.listJobs(session.sessionId,{limit:1000,offset:jobOffset});all.push(...page);if(page.length<1000)break;}
  if(sessions.length<1000)return all.filter(job=>!job.request.guiSessionId || !history.isSessionPurged({workspace,sessionId:job.request.guiSessionId}));
 }
}
function dispatch(r){
 if(r.op==='readQueue'){
  const row=store.db.prepare('SELECT body FROM natsum_pending_queue WHERE workspace=?').get(r.workspace);
  return row?JSON.parse(row.body):[];
 }
 if(r.op==='writeQueue'){
  if(!r.items.length)store.db.prepare('DELETE FROM natsum_pending_queue WHERE workspace=?').run(r.workspace);
  else store.db.prepare('INSERT OR REPLACE INTO natsum_pending_queue(workspace,body) VALUES(?,?)').run(r.workspace,JSON.stringify(r.items));
  return true;
 }
 if(r.op==='open'){
  history.assertSessionActive({workspace:r.workspace,sessionId:r.guiSessionId});
  if(store.db.prepare('SELECT 1 FROM requests WHERE request_id=?').get(r.requestId))throw Object.assign(Error('Request already recorded; attach to the existing run'),{code:'DUPLICATE_REQUEST'});
  const session=store.createSession({requestId:'run-session:'+digest(r.workspace+'\0'+r.guiSessionId+'\0'+r.executor),workspace:r.workspace,executor:r.executor});
  const job=store.createJob({sessionId:session.sessionId,request:{requestId:r.requestId,workspace:r.workspace,task:r.task||'chat',executor:r.executor,
   model:r.model,guiSessionId:r.guiSessionId,initialTurn:r.turn,requiredCapabilities:[],allowedActions:[],allowRemote:r.model.provider==='DeekSuck'}});
  if(job.state==='queued')store.transitionJob({jobId:job.jobId,eventId:uuid(),state:'starting'});
  if(store.getJob(job.jobId).state==='starting')store.transitionJob({jobId:job.jobId,eventId:uuid(),state:'running'});
  return store.getJob(job.jobId);
 }
 if(r.op==='frame'){
  const job=store.getJob(r.jobId),kind=['text','reasoning','tool','approval','usage','error','gap'].includes(r.frame.kind)?r.frame.kind:'tool';
  return store.appendEvent({eventId:r.eventId,jobId:job.jobId,sessionId:job.sessionId,occurredAt:new Date().toISOString(),executor:job.request.executor,kind,durability:'committed',data:{frame:r.frame}}).sequence;
 }
 if(r.op==='cancel')return store.requestCancel({jobId:r.jobId,requestId:r.requestId});
 if(r.op==='background')return store.transaction(()=>{
  const job=store.getJob(r.jobId);
  history.assertSessionActive({workspace:job.request.workspace,sessionId:job.request.guiSessionId});
  const sequence=dispatch({op:'frame',jobId:r.jobId,eventId:r.eventId,frame:r.frame});
  if(r.turn)history.reviseRunProjection({workspace:job.request.workspace,sessionId:job.request.guiSessionId,turn:r.turn});
  return sequence;
 });
 if(r.op==='settle')return store.transaction(()=>{
  const job=store.getJob(r.jobId);
  if(r.state==='cancelled' && job.state!=='cancelling')store.requestCancel({jobId:r.jobId,requestId:'cancel-final:'+r.jobId});
  store.transitionJob({jobId:r.jobId,eventId:uuid(),state:r.state,...(r.state==='cancelled'?{confirmation:{source:'native-worker-finalizer',reference:r.jobId}}:{})});
  if(r.turn){
   let loaded;try{loaded=history.load({workspace:job.request.workspace,sessionId:job.request.guiSessionId});}
   catch(error){if(error.code!=='NOT_FOUND')throw error;loaded={turns:[]};}
   history.append({workspace:job.request.workspace,sessionId:job.request.guiSessionId,expectedTurnCount:loaded.turns.length,turn:r.turn,nativeCompleted:r.terminalFrame?.kind==='done'&&r.state==='completed'});
  }
  return [{kind:'run_end',turn:r.turn},r.terminalFrame||{kind:'done'}].map(frame=>{
   const sequence=dispatch({op:'frame',jobId:r.jobId,eventId:uuid(),frame});return {...frame,sequence,seq:sequence};
  });
 });
 if(r.op==='purge')return history.purge({workspace:r.workspace,sessionId:r.sessionId??r.guiSessionId,
  expectedTurnCount:r.expectedTurnCount,expectedUpdatedAt:r.expectedUpdatedAt});
 if(r.op==='list')return jobs(r.workspace).map(job=>({job,frames:frames(job)}));
 if(r.op==='recover'){
  let recovered=0;
  for(const job of jobs(r.workspace))if(!['completed','failed','cancelled','uncertain'].includes(job.state)){
   store.transitionJob({jobId:job.jobId,eventId:uuid(),state:'uncertain'});recovered++;
  }
  return recovered;
 }
 throw Error('Unknown run operation');
}
try{
 for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
  let r;
  try{r=JSON.parse(line);process.stdout.write(JSON.stringify({id:r.id,ok:true,value:dispatch(r)})+'\n');}
  catch(error){process.stdout.write(JSON.stringify({id:r?.id,ok:false,error:{code:error.code||'run_store_error',message:error.message}})+'\n');}
 }
}finally{history.close();}
