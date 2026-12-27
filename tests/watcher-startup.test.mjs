import {test} from 'node:test';
import assert from 'node:assert/strict';
import {tmpdir} from 'node:os';
import {mkdtemp,realpath,mkdir,rm,writeFile,utimes} from 'node:fs/promises';
import {join} from 'node:path';
import {setTimeout as delay} from 'node:timers/promises';
import {createNatsumFileWatcher} from '../backend/natsum-core/src/file-watcher.mjs';

test('registration gap refreshes once, suppressing duplicates and events after disposal',async t=>{
 const root=await realpath(await mkdtemp(join(tmpdir(),'natsum-watch-')));
 t.after(()=>rm(root,{recursive:true,force:true}));
 const watchers=new Map(),profile=join(root,'features');
 const native={
  watch:async({path})=>({id:path}),
  onDynamicChange:id=>fn=>{watchers.set(id,fn);return {dispose:()=>watchers.delete(id)};},
  unwatch:async()=>{},disposeAll:()=>{}
 };
 const owner=createNatsumFileWatcher({native,workspace:root,profile,ownedPath:async()=>{}});
 t.after(()=>owner.disposeAll());
 const events={};
 for(const kind of ['missed','native','disposed','unchanged']){
  const path=join(root,kind);
  await mkdir(path);
  await utimes(path,100,100);
  const {id}=await owner.watch({path});
  events[kind]=[];
  const sub=owner.onDynamicChange(id)(event=>events[kind].push(event));
  if(kind!=='unchanged')await writeFile(join(path,'new'),'ok');
  if(kind==='disposed')sub.dispose();
 }
 const path=join(root,'native');
 const event={dirPath:path,changedPath:join(path,'new')};
 const lazy=join(root,'.zcode','workflows');
 const {id}=await owner.watch({path:lazy});
 events.workflow=[];
 owner.onDynamicChange(id)(item=>events.workflow.push(item));
 await mkdir(lazy,{recursive:true});
 await delay(420);
 watchers.get(path)(event);
 await delay(1200);
 assert.deepEqual(events,{missed:[{dirPath:join(root,'missed')}],native:[event],disposed:[],unchanged:[],
  workflow:[{dirPath:lazy}]});
 assert(watchers.has(lazy));
});
