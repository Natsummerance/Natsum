// MSYS creates privileged signal pipes even for a simple echo. Reuse the
// Windows shell used by DSH. Never load a profile or change machine policy.
import {isAbsolute,join} from 'node:path';

export function windowsShell(){
 const root=process.env.SystemRoot??process.env.SYSTEMROOT;
 if(process.platform!=='win32'||!root||!isAbsolute(root))throw Error('No Windows system directory');
 return {command:join(root,'System32','WindowsPowerShell','v1.0','powershell.exe'),
  args:['-NoLogo','-NoProfile','-NonInteractive','-Command']};
}

export function workspaceLauncher(){
 if(process.env.NATSUM_WORKSPACE_SANDBOX!=='1')throw Error('Windows workspace sandbox unavailable');
 const prefix=JSON.parse(process.env.NATSUM_WINDOWS_SANDBOX_PREFIX);
 if(prefix.length!==4||prefix[2]!=='run'||!isAbsolute(prefix[0])||!isAbsolute(prefix[1]))
  throw Error('Invalid Windows workspace sandbox');
 return prefix;
}

export function shellEnvironment(){
 const env={};
 for(const [key,value] of Object.entries(process.env)){
  if(/^(?:PATH|HOME|SYSTEMROOT|WINDIR|SYSTEMDRIVE|COMSPEC|PROGRAMFILES(?:\(X86\))?|PROGRAMDATA|PROCESSOR_ARCHITECTURE|NUMBER_OF_PROCESSORS|TEMP|TMP|TMPDIR|USERPROFILE|USERNAME|APPDATA|LOCALAPPDATA|XDG_\w+|LANG|TERM|NO_COLOR|GIT_CONFIG_GLOBAL|SSH_AUTH_SOCK|PATHEXT)$/i.test(key))env[key]=value;
 }
 env.SHELL=windowsShell().command;
 return env;
}

export function payload(command){
 if(typeof command!=='string'||!command.trim()||command.includes('\0'))throw Error('Invalid workspace command');
 // Environment values may not exceed 32767 UTF-16 units. Keep surrogate
 // pairs intact, and never place user text in the outer launcher command.
 const parts=command.match(/[\s\S]{1,8000}/gu);
 const fields={NATSUM_PARTS:String(parts.length)};
 parts.forEach((part,i)=>{fields['NATSUM_PART_'+i]=part;});
 return fields;
}

// Keep long scripts off the CreateProcess command line. Only the restricted
// PowerShell child parses the approved text. No scripts or credentials on disk.
const longCommand=[
 '$natsumParts = for($i=0;$i -lt [int]$env:NATSUM_PARTS;$i++){[Environment]::GetEnvironmentVariable("NATSUM_PART_"+$i)}',
 'for($i=0;$i -lt [int]$env:NATSUM_PARTS;$i++){[Environment]::SetEnvironmentVariable("NATSUM_PART_"+$i,$null)}',
 '$env:NATSUM_PARTS=$null',
 '& ([ScriptBlock]::Create(($natsumParts -join "")))'
].join(';');
export function commandFromEnvironment(env,keepOffCommandLine=false){
 if(keepOffCommandLine||env.NATSUM_PARTS!=='1')return longCommand;
 const command=env.NATSUM_PART_0;
 delete env.NATSUM_PARTS;
 delete env.NATSUM_PART_0;
 return command;
}

// OpenCode retains its durable shell lifecycle. Only this fixed launcher and
// an opaque receipt go through the trusted transport's command parser.
export function windowsTicket(input,id){
 if(!/^[0-9a-f-]{36}$/.test(id))throw Error('Invalid command receipt');
 const [node,runner,,lease]=workspaceLauncher();
 const env={...payload(input.command),NATSUM_NODE:node,NATSUM_RUNNER:runner,
  NATSUM_SHELL_JOB:JSON.stringify({nonce:id,lease})};
 return {shell:windowsShell().command,env,command:'& $env:NATSUM_NODE $env:NATSUM_RUNNER shell '+id};
}

// Claude SDK tools execute in the existing DSH lease, including on cancel.
export async function windowsCommand(input,{cwd,signal,onOutput}={}){
 workspaceLauncher();
 if(!isAbsolute(cwd))throw Error('Invalid workspace directory');
 const {command,args}=windowsShell();
 const {spawnGuarded}=await import('../native-runtime.mjs');
 const env={...shellEnvironment(),...payload(input.command)};
 const max=input.run_in_background?7200000:600000;
 const timeout=Math.max(1,Math.floor(Math.min(Number(input.timeout)||(input.run_in_background?1800000:120000),max)));
 signal?.throwIfAborted();
 return new Promise((resolve,reject)=>{
  const child=spawnGuarded(command,[...args,commandFromEnvironment(env)],{cwd,env,timeout,signal,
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
