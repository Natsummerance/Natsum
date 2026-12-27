import test from 'node:test';
import assert from 'node:assert/strict';
import {createAttachmentScopes,createServiceEvents} from '../backend/natsum-core/src/service-events.mjs';

test('Pocket expires lost attachments only after reconnect grace, including a pending native call',async t=>{
 t.mock.timers.enable({apis:['setInterval']});
 let time=0;
 const advance=ms=>{time+=ms;t.mock.timers.tick(ms);};
 const now=()=>time;
 const scopes=createAttachmentScopes({now});
 const closed=[],released=[];
 const use=(key,run)=>scopes.use(key,key!=='desktop',()=>({dispose(){closed.push(key);}}),run);
 const events=(key,method)=>use(key,row=>{
  row.events??=createServiceEvents({agent:{}},{now,allowed:{agent:['onEvent']},checkPaths:async()=>{},
   ProxyChannel:{fromService:()=>({listen:()=>emit=>{emit('queued');return {dispose:()=>released.push(key)};}})}});
  return row.events.call(method,[{id:'same',service:'agent',event:'onEvent'}]);
 });
 for(const key of ['lost','live','desktop'])await events(key,'subscribe');
 let finish;
 const pending=use('running',()=>new Promise(resolve=>{finish=resolve;}));
 advance(120000);
 assert.deepEqual(closed,[]);
 assert.equal((await events('live','poll')).events[0].value,'queued');
 advance(30000);
 assert.deepEqual(closed,['lost']);
 assert.equal(released.filter(key=>key==='lost').length,1);
 assert.equal((await events('live','poll')).closed,false);
 finish();await pending;
 advance(120000);
 assert.deepEqual(closed,['lost']);
 advance(30000);
 assert.deepEqual(closed,['lost','live','running']);
 await scopes.dispose();
 assert.deepEqual(closed,['lost','live','running','desktop']);
 assert.deepEqual(released.sort(),['desktop','live','lost']);
});

test('512 abandoned pages cannot exhaust the next attachment after lease expiry',async t=>{
 t.mock.timers.enable({apis:['setInterval']});
 let time=0,count=0;
 const scopes=createAttachmentScopes({now:()=>time});
 const use=key=>scopes.use(key,true,()=>({dispose(){count++;}}),()=>key);
 for(let i=0;i<512;i++)await use(i);
 await assert.rejects(use(512),/Too many/);
 time=120001;
 assert.equal(await use(512),512);
 assert.equal(count,512);
 await scopes.dispose();
 assert.equal(count,513);
});
