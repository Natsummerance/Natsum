// Private per-process control capability, never an account/model credential.
import {readFile,writeFile,rename,unlink} from 'node:fs/promises';
import {join} from 'node:path';
export async function publishSourceOwnerReceipt({profile,workspace,origin=process.env.NATSUM_LOCAL_ORIGIN,
 capability=process.env.NATSUM_LOCAL_CAPABILITY,ownerPid=Number(process.env.NATSUM_OWNER_PID)}){
 if(process.env.NATSUM_HOST_OWNER!=='1'||!origin||!capability)return async()=>{};
 if(!Number.isSafeInteger(ownerPid)||ownerPid<1)throw Error('Native owner PID required');
 const path=join(profile,'source-owner.json'),nodePid=process.pid;
 const row={version:1,ownerPid,nodePid,origin,workspace,capability};
 let previous;try{previous=JSON.parse(await readFile(path,'utf8'));}catch(error){if(error.code!=='ENOENT')throw error;}
 if(previous&&previous.ownerPid!==ownerPid){
  let alive=false;try{process.kill(previous.ownerPid,0);alive=true;}catch(error){if(error.code==='EPERM')alive=true;}
  if(alive)throw Object.assign(Error('Another live Natsum owner holds this private profile'),{code:'natsum_source_owner_conflict'});
 }
 const temporary=path+'.'+nodePid+'.tmp';
 await writeFile(temporary,JSON.stringify(row)+'\n',{mode:0o600,flag:'wx'});await rename(temporary,path);
 return async()=>{try{const current=JSON.parse(await readFile(path,'utf8'));if(current.nodePid===nodePid&&current.ownerPid===ownerPid)await unlink(path);}catch(error){if(error.code!=='ENOENT')throw error;}};
}
