// Keep DSH's runner selection, probes and denial handling. Its desktop
// profile normally grants every project the machine's shared /tmp. A Natsum
// worker already has a private TMPDIR for its shell, sockets and Git helpers.
import {realpathSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {basename,isAbsolute,relative,sep} from 'node:path';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {dshRequire} from './dsh-dependencies.mjs';

const {LocalSandboxProvider}=await import(pathToFileURL(dshRequire.resolve('@deepseek-ai/dsh-sandbox-local')).href);

function contains(root,path){
 const child=relative(root,realpathSync.native(path));
 return !isAbsolute(child)&&child!=='..'&&!child.startsWith('..'+sep);
}

export default class WorkspaceSandbox extends LocalSandboxProvider {
 async confine(argv,policy,signal){
  // A resumed session or a tool's current directory may differ from the
  // selected project. Neither can grant a parent repo or extra write roots.
  if(policy.mode==='workspace-write'&&process.env.NATSUM_WORKSPACE){
   const root=realpathSync.native(process.env.NATSUM_WORKSPACE);
   policy={...policy,workspaceRoot:contains(root,policy.workspaceRoot)?policy.workspaceRoot:root,
    additionalWritableRoots:policy.additionalWritableRoots?.filter(path=>contains(root,path))};
  }
  if(policy.mode==='workspace-write'&&process.platform==='win32'){
   // Ask DSH for native runner/denial facts without materializing its
   // persistent workspace ACLs. Our supervisor owns a disposable grant.
   if(process.env.NATSUM_DSH_JOB_GRANT!=='1')throw Error('No active DSH write grant');
   const result=await super.confine(argv,{...policy,mode:'read-only'},signal);
   const id=realpathSync.native(tmpdir()),root=realpathSync.native(process.env.NATSUM_WORKSPACE);
   const runner=fileURLToPath(new URL('./sandbox-runner.mjs',import.meta.url));
   return {...result,argv:[process.execPath,runner,'run',JSON.stringify({id,roots:[id,root]}),...argv]};
  }
  const result=await super.confine(argv,policy,signal);
  if(policy.mode!=='workspace-write')return result;
  const shared=realpathSync.native('/tmp'),scratch=realpathSync.native(tmpdir());
  if(realpathSync.native(policy.workspaceRoot)===shared)return result;
  const wrapped=[...result.argv];
  // Only edit the trusted runner prefix. In particular, a command argument
  // spelled "--rw /tmp" is user input and must pass through unchanged.
  const boundary=wrapped.length-argv.length-1;
  if(wrapped[boundary]!=='--')throw Error('Invalid DSH runner prefix');
  if(basename(wrapped[0])==='sandbox-exec'&&wrapped[1]==='-p'){
   // DSH already grants the canonical process TMPDIR in this profile.
   wrapped[2]=wrapped[2].replace('(subpath '+JSON.stringify(shared)+')','');
  }else if(basename(wrapped[0])==='landlock-run'){
   for(let index=1;index+1<boundary;index+=2){
    if(wrapped[index]==='--rw'&&wrapped[index+1]==='/tmp'){
     if(scratch!==shared)wrapped[index+1]=scratch;
     else wrapped.splice(index,2);
     break;
    }
   }
  }else if(basename(wrapped[0])==='bwrap'&&scratch.startsWith('/tmp/')){
   // Keep this worker's TMPDIR usable across tool calls while leaving all
   // other host temp directories hidden behind DSH's own tmpfs.
   wrapped.splice(boundary,0,'--bind',scratch,scratch);
  }
  return {...result,argv:wrapped};
 }
}
