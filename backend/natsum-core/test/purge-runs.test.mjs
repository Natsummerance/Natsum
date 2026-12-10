import test from 'node:test';
import assert from 'node:assert/strict';
import {mkdtemp,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {ConversationHistory} from '../src/history.mjs';

test('purge atomically removes owned durable runs and fences stale session replay',async t=>{
 const directory=await mkdtemp(join(tmpdir(),'natsum-purge-runs-'));t.after(()=>rm(directory,{recursive:true,force:true}));
 const path=join(directory,'fixture.sqlite'),history=new ConversationHistory(path),store=history.store;
 t.after(()=>history.close());
 const turn=id=>({id,text:'synthetic request',answer:'synthetic answer',reasoning:'',model:'fixture',started:100,ended:200,state:'completedSuccess'});
 function run(workspace,key,state='completed'){
  const session=store.createSession({requestId:'session:'+key,workspace,executor:'pi'});
  const job=store.createJob({sessionId:session.sessionId,request:{requestId:key,workspace,guiSessionId:'same-gui-id',task:'chat',executor:'pi',model:{id:'fixture',provider:'oMLX'},requiredCapabilities:[],allowedActions:[],allowRemote:false}});
  store.transitionJob({jobId:job.jobId,eventId:key+':starting',state:'starting'});
  store.transitionJob({jobId:job.jobId,eventId:key+':running',state:'running'});
  store.appendEvent({eventId:key+':frame',jobId:job.jobId,sessionId:session.sessionId,occurredAt:new Date().toISOString(),executor:'pi',kind:'text',durability:'committed',data:{frame:{kind:'text',text:'synthetic body'}}});
  if(state==='completed')store.transitionJob({jobId:job.jobId,eventId:key+':done',state});
  return job;
 }
 const own=run('/a','run-a'),other=run('/b','run-b');
 history.append({workspace:'/a',sessionId:'same-gui-id',turn:turn('run-a'),expectedTurnCount:0});
 history.append({workspace:'/b',sessionId:'same-gui-id',turn:turn('run-b'),expectedTurnCount:0});
 assert.throws(()=>history.purge({workspace:'/a',sessionId:'same-gui-id',expectedTurnCount:0,expectedUpdatedAt:200}),e=>e.code==='REVISION_CONFLICT');
 assert.equal(store.getJob(own.jobId).state,'completed');
 const result=history.purge({workspace:'/a',sessionId:'same-gui-id',expectedTurnCount:1,expectedUpdatedAt:200});
 assert.deepEqual(result,{deleted:true,removedRunIds:['run-a']});
 assert.equal(store.db.prepare('SELECT COUNT(*) AS n FROM events WHERE job_id=?').get(own.jobId).n,0);
 assert.equal(store.db.prepare('SELECT COUNT(*) AS n FROM requests WHERE target_id=?').get(own.jobId).n,0);
 assert.throws(()=>store.getJob(own.jobId),e=>e.code==='NOT_FOUND');
 assert.equal(store.getJob(other.jobId).state,'completed');
 assert.equal(history.load({workspace:'/b',sessionId:'same-gui-id'}).turns.length,1);
 assert.throws(()=>history.append({workspace:'/a',sessionId:'same-gui-id',turn:turn('stale'),expectedTurnCount:0}),e=>e.code==='SESSION_PURGED');
 assert.throws(()=>history.assertSessionActive({workspace:'/a',sessionId:'same-gui-id'}),e=>e.code==='SESSION_PURGED');
 assert.equal(history.isSessionPurged({workspace:'/b',sessionId:'same-gui-id'}),false);
 assert.deepEqual(history.purge({workspace:'/a',sessionId:'same-gui-id'}),{deleted:true,removedRunIds:[]});
 run('/active','run-active','running');
 assert.throws(()=>history.purge({workspace:'/active',sessionId:'same-gui-id'}),e=>e.code==='RUN_CONFLICT');
 assert.equal(history.isSessionPurged({workspace:'/active',sessionId:'same-gui-id'}),false);
});
