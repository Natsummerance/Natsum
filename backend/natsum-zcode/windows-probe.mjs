// Loaded only by the disposable, single-kernel Windows adapter check.
// Never serialize command lines, environment values, PIDs, paths or output.
import {ChildProcess} from 'node:child_process';
import {errorMonitor} from 'node:events';
import {basename,dirname,join} from 'node:path';
import {existsSync} from 'node:fs';

if(process.platform==='win32'&&process.env.NATSUM_REQUIRE_SANDBOX==='1'&&
   process.env.NATSUM_TEST_KERNELS==='zcode'&&process.argv[2]==='app-server'){
 const seen=new Set();
 const mark=(kind,step)=>{
  const key=kind+'.'+step;
  if(!seen.has(key)){seen.add(key);process.stderr.write('NATSUM_ZCODE_STAGE '+key+'\n');}
 };
 const original=ChildProcess.prototype.spawn;
 ChildProcess.prototype.spawn=function(options){
  let result;
  try{result=original.call(this,options);}
  catch(error){mark('spawn','rejected');throw error;}
  const kind=basename(this.spawnfile??'').toLowerCase().replace(/\.exe$/,'');
  if(!['git','taskkill','where','bash','sh','cmd','powershell','node','reg'].includes(kind))return result;
  mark(kind,'start');
  if(kind==='powershell'){
   const io=options.stdio;
   mark(kind,Array.isArray(io)&&typeof io[1]==='number'&&io[1]===io[2]?'file':'pipe');
   mark(kind,options.envPairs?.some(key=>key.startsWith('NATSUM_PARTS='))?'long':'short');
   // The two synthetic commands both create a local marker. Observe only
   // existence, and only in the explicit test's private temporary workspace.
   const cwd=typeof options.cwd==='string'?options.cwd:process.cwd();
   if(basename(cwd)==='workspace'&&basename(dirname(cwd)).startsWith('natsum-native-test-')){
    const created=()=>existsSync(join(cwd,'local.txt'))||existsSync(join(cwd,'command.txt'));
    if(!created()){
     const check=()=>{if(created())mark(kind,'wrote');};
     const timer=setInterval(check,500).unref();
     this.once('exit',()=>{clearInterval(timer);check();});
    }
   }
   const wait=setTimeout(()=>mark(kind,'slow'),5000).unref();
   this.once('close',()=>clearTimeout(wait));
  }
  this.once(errorMonitor,()=>mark(kind,'failed'));
  this.once('exit',code=>mark(kind,code===0?'success':'failure'));
  this.once('close',()=>mark(kind,'closed'));
  return result;
 };
 mark('probe','ready');
}
