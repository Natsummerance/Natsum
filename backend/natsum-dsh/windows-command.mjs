// MSYS creates privileged signal pipes even for a simple echo. Reuse the
// system shell used by DSH on Windows. This never loads a profile or changes
// machine policy. A native CLI already inside the token needs only argv.
import {isAbsolute,join} from 'node:path';

export function windowsShell(){
 const root=process.env.SystemRoot??process.env.SYSTEMROOT;
 if(process.platform!=='win32'||!root||!isAbsolute(root))throw Error('No Windows system directory');
 return {command:join(root,'System32','WindowsPowerShell','v1.0','powershell.exe'),
  args:['-NoLogo','-NoProfile','-NonInteractive','-Command']};
}

// Called only by trusted SDK transports. Shells must run inside the very
// same revocable DSH lease as the other native tools, including on cancel.
export async function windowsCommand(input,{cwd,signal,onOutput}={}){
 if(!process.env.NATSUM_WINDOWS_SANDBOX_PREFIX||process.env.NATSUM_WORKSPACE_SANDBOX!=='1')
  throw Error('Windows workspace sandbox unavailable');
 if(typeof input?.command!=='string'||!input.command.trim()||input.command.includes('\0')||!isAbsolute(cwd))
  throw Error('Invalid workspace command');
 const {command,args}=windowsShell();
 const {spawnGuarded}=await import('../native-runtime.mjs');
 const env={...process.env};
 for(const key of Object.keys(env)){
  if(/^(NATSUM_|CLAUDE_|ANTHROPIC_|OPENAI_|OPENCODE_|BASH_ENV$)/i.test(key))delete env[key];
 }
 env.SHELL=command;
 const max=input.run_in_background?7200000:600000;
 const timeout=Math.max(1,Math.floor(Math.min(Number(input.timeout)||(input.run_in_background?1800000:120000),max)));
 signal?.throwIfAborted();
 return new Promise((resolve,reject)=>{
  const child=spawnGuarded(command,[...args,input.command],{cwd,env,timeout,signal,
   windowsHide:true,stdio:['pipe','pipe','pipe']});
  let output='',truncated=false;
  function collect(chunk){
   output+=chunk;
   if(output.length>100000){output=output.slice(-100000);truncated=true;}
   onOutput?.(chunk);
  }
  child.once('error',reject);
  child.stdin?.end();
  child.stdout?.setEncoding('utf8').on('data',collect);
  child.stderr?.setEncoding('utf8').on('data',collect);
  child.once('close',(exitCode,signal)=>resolve({
   exitCode,signal,output:truncated?'…\n'+output:output
  }));
 });
}
