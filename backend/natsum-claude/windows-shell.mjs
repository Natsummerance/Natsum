// Claude's compiled Windows CLI cannot create its named child stdio under
// WRITE_RESTRICTED. The official SDK supports a tool alias for exactly this
// case. Run PowerShell inside the same revocable lease, never in the bridge.
import {createSdkMcpServer,tool} from '@anthropic-ai/claude-agent-sdk';
import {z} from 'zod';
import {windowsCommand} from '../natsum-dsh/windows-command.mjs';
import {emit,tool as report} from '../native-runtime.mjs';
import {randomUUID} from 'node:crypto';
import {join} from 'node:path';
import {open} from 'node:fs/promises';

const alias='mcp__natsum_shell__powershell';
const text=(text,isError=false)=>({content:[{type:'text',text}],isError});
function outcome({output,exitCode,signal}){
 return text(output+(exitCode===0?'':'\nExit '+(signal??exitCode))||'Exit 0',exitCode!==0);
}

export function install(options,runtime,background,handedOff,enabled){
 const jobs=new Map();
 const notify=()=>emit({kind:'background',scope:'actor',active:jobs.size+background.size>0,count:jobs.size+background.size});
 const shell=tool('powershell','Run Windows PowerShell in this workspace. Use PowerShell syntax, not Bash.',{
  command:z.string().min(1),description:z.string().optional(),timeout:z.number().positive().optional(),
  run_in_background:z.boolean().optional(),
 },async(input,extra)=>{
  if(!enabled())return text('This session is read-only',true);
  if(!input.run_in_background)return outcome(await windowsCommand(input,{cwd:runtime.workspace,signal:extra.signal}));
  const id=extra._meta?.['claudecode/toolUseId']??randomUUID(),controller=new AbortController();
  const path=join(process.env.TMPDIR,'shell-'+randomUUID()+'.log');
  const file=await open(path,'wx');
  const output=file.createWriteStream();
  output.once('error',()=>controller.abort());
  jobs.set(id,controller);handedOff.add(id);notify();
  windowsCommand(input,{cwd:runtime.workspace,signal:controller.signal,onOutput:value=>output.write(value)})
   .then(outcome,error=>text(error.message,true))
   .then(result=>report(id,'PowerShell',controller.signal.aborted?'cancelled':result.isError?'failed':'succeeded',
     result.content[0].text,{input}))
   .finally(()=>{output.end();jobs.delete(id);notify();});
  return text('PowerShell running in the background. Output file: '+path);
 },{alwaysLoad:true});
 options.mcpServers={...options.mcpServers,natsum_shell:createSdkMcpServer({name:'natsum_shell',tools:[shell]})};
 options.disallowedTools.push('Bash','PowerShell');
 options.toolAliases={Bash:alias,PowerShell:alias};
 const permission=options.canUseTool;
 options.canUseTool=(name,args,context)=>permission(name===alias?'PowerShell':name,args,context);
 return {jobs,notify,close(){for(const controller of jobs.values())controller.abort();}};
}
