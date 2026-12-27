// Retain the original Gloom fs.watch implementation and its coalescing logic.
// ZCode creates the two saved-workflow directories lazily, on the first save.
import {randomUUID} from 'node:crypto';
import {lstat,realpath} from 'node:fs/promises';
import {basename,dirname,isAbsolute,join,relative,resolve,sep} from 'node:path';

export function createNatsumFileWatcher({native,workspace,profile,ownedPath}){
 const handles=new Map();
 const globalRoot=join(dirname(profile),'kernel-homes','zcode');
 const globalDirectory=join(globalRoot,'.zcode','workflows');
 const projectDirectory=join(workspace,'.zcode','workflows');

 async function locate(row){
  if(!row.lazy)return {path:row.target,modified:(await lstat(row.target)).mtimeMs};
  // Only walk down from the trusted root, never ascend to a user's HOME.
  // No other application data or sibling names are forwarded to the UI.
  let path=row.root;
  let info=await lstat(path);
  if(!info.isDirectory())throw Error('Invalid workflow root');
  for(const part of relative(row.root,row.target).split(sep)){
   const next=join(path,part);
   try{
    const entry=await lstat(next);
    if(!entry.isDirectory())throw Error('Workflow directory cannot be a file or symbolic link');
    path=next;info=entry;
   }catch(error){
    if(error.code!=='ENOENT')throw error;
    break;
   }
  }
  return {path,identity:[info.dev,info.ino].join(':'),modified:info.mtimeMs};
 }
 async function detach(binding){
  if(!binding)return;
  clearTimeout(binding.settle);
  binding.subscription?.dispose();
  await native.unwatch({id:binding.id});
 }
 async function release(id){
  const row=handles.get(id);
  if(!row)return;
  handles.delete(id);
  clearTimeout(row.orphanTimer);
  row.listeners.clear();
  await detach(row.binding);
 }
 function scheduleRelease(row){
  clearTimeout(row.orphanTimer);
  row.orphanTimer=setTimeout(()=>{void release(row.id);},120000);
  row.orphanTimer.unref?.();
 }
 function emit(row,event){
  if(!handles.has(row.id))return;
  if(!row.listeners.size)row.pending=event;
  for(const listener of row.listeners)listener(event);
 }
 // A change made while the OS installs its first watch can be missed.
 // Reconcile metadata once, letting the native debounce queue flush first.
 // Never poll the tree or invent a filename for a coalesced directory change.
 function checkStartup(row,binding){
  binding.settle=setTimeout(async()=>{
   const current=()=>handles.has(row.id)&&row.binding===binding&&!binding.observed;
   if(!current())return;
   let after;
   try{after=await locate(row);}
   catch{
    if(current())emit(row,{dirPath:row.path});
    return;
   }
   if(!current())return;
   const moved=after.path!==binding.path||after.identity!==binding.identity;
   if(!moved&&(binding.path!==row.target||after.modified===binding.modified))return;
   binding.settle=setTimeout(()=>{
    if(!current())return;
    row.updates=row.updates.then(async()=>{
     if(!current())return;
     if(moved&&row.lazy)await bind(row);
     if(!binding.observed)emit(row,{dirPath:row.path});
    }).catch(()=>release(row.id));
   },1100);
   binding.settle.unref?.();
  },300);
  binding.settle.unref?.();
 }
 async function bind(row){
  for(;;){
   if(!handles.has(row.id))return;
   const target=await locate(row);
   if(target.path===row.binding?.path&&target.identity===row.binding.identity)return;
   let watch;
   try{watch=await native.watch({path:target.path,recursive:row.recursive&&target.path===row.target});}
   catch(error){
    if(row.lazy&&(await locate(row)).identity!==target.identity)continue;
    throw error;
   }
   const binding={...watch,...target};
   if(!handles.has(row.id)){await detach(binding);return;}
   const old=row.binding;
   row.binding=binding;
   checkStartup(row,binding);
   binding.subscription=native.onDynamicChange(watch.id)(event=>{
    if(!handles.has(row.id)||row.binding!==binding)return;
    binding.observed=true;
    clearTimeout(binding.settle);
    if(!row.lazy){emit(row,event);return;}
    row.updates=row.updates.then(async()=>{
     if(!handles.has(row.id)||row.binding!==binding)return;
     await bind(row);
     if(binding.path!==row.target&&binding===row.binding)return;
     const changed=event.changedPath;
     emit(row,{dirPath:row.path,...(binding.path===row.target&&changed&&dirname(changed)===row.target?
      {changedPath:join(row.path,basename(changed))}:{})});
    }).catch(()=>release(row.id));
   });
   await detach(old);
   if(!row.lazy)return;
   // A save may have landed between the first stat and listener registration.
   // Recheck once the original listener is live so the first save isn't lost.
   let after;
   try{after=await locate(row);}catch(error){await release(row.id);throw error;}
   if(after.identity===target.identity&&after.path===target.path)return;
   emit(row,{dirPath:row.path});
  }
 }
 return {
  async watch(params){
   if(!params||typeof params.path!=='string'||!isAbsolute(params.path)||
     (params.recursive!==undefined&&typeof params.recursive!=='boolean'))throw Error('Invalid watch target');
   const path=resolve(params.path),id=randomUUID();
   const global=path===globalDirectory;
   const project=path===projectDirectory||path===join(workspace,'.gloom','workflows');
   const lazy=global||project;
   if(!global){
    await ownedPath(path);
    if(!project)await ownedPath(await realpath(path));
   }
   const row={id,path,lazy,root:global?dirname(profile):workspace,target:project?projectDirectory:path,
    recursive:params.recursive===true,listeners:new Set(),updates:Promise.resolve()};
   handles.set(id,row);
   try{await bind(row);scheduleRelease(row);return {id};}
   catch(error){await release(id);throw error;}
  },
  async unwatch({id}){await release(id);},
  onDynamicChange(id){
   return listener=>{
    const row=handles.get(id);
    if(!row)return {dispose(){}};
    clearTimeout(row.orphanTimer);
    row.listeners.add(listener);
    if(row.pending){const event=row.pending;delete row.pending;listener(event);}
    return {dispose(){
     if(row.listeners.delete(listener)&&!row.listeners.size)void release(id);
    }};
   };
  },
  disposeAll(){
   for(const id of handles.keys())void release(id);
   native.disposeAll();
  },
 };
}
