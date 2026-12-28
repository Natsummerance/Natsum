// Supplying any formatter object turns on the complete built-in list in
// OpenCode 2.4.6. Preserve its default (off) until a project opts in to a
// specific command. Keep its extension matching, order and post-edit timing.
import {lstat,readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {join} from 'node:path';
import {workspacePath} from '../native-runtime.mjs';
import {workspaceLauncher} from '../natsum-dsh/windows-command.mjs';

const builtins=('gofmt mix oxfmt prettier biome zig clang-format ktlint ruff air uv rubocop standardrb '+
 'htmlbeautifier dart ocamlformat terraform latexindent gleam shfmt nixfmt rustfmt pint ormolu cljfmt dfmt').split(' ');
function configuration(text,path){
 try{return JSON.parse(text);}
 catch{
  // Parse JSONC with the TypeScript package already bundled in the editor.
  // Never import code from the project, or resolve file/env substitutions.
  const require=createRequire(import.meta.url);
  for(const dir of ['../../node_modules/typescript','../../frontend/gloom-app/node_modules/typescript']){
   let ts;
   try{ts=require(fileURLToPath(new URL(dir,import.meta.url)));}catch{continue;}
   const result=ts.parseConfigFileTextToJson(path,text);
   return result.error?undefined:result.config;
  }
 }
}

export async function windowsFormatters(runtime){
 if(runtime.planMode||runtime.permission!=='workspace-write'||runtime.parentWorkflowSession)return false;
 const entries=new Map();
 for(const dir of ['', '.opencode'])for(const name of ['opencode.json','opencode.jsonc']){
  const path=join(runtime.workspace,dir,name);
  const file=await lstat(path).catch(()=>undefined);
  if(!file?.isFile()||file.size>1024*1024||!await workspacePath(runtime.workspace,path))continue;
  const raw=await readFile(path,'utf8').catch(()=>undefined);
  if(!raw)continue;
  const rules=configuration(raw,path)?.formatter;
  if(typeof rules==='boolean'){entries.clear();continue;}
  if(!rules||typeof rules!=='object'||Array.isArray(rules))continue;
  for(const [id,rule] of Object.entries(rules)){
   if(!/^[a-z0-9_.-]+$/i.test(id)||['constructor','__proto__','prototype'].includes(id)||!rule)continue;
   entries.set(id,{...entries.get(id),...rule});
  }
 }
 let formatters;
 for(const [id,{command,disabled,extensions,environment}] of entries){
  if(disabled||!Array.isArray(command)||!command.length||!command[0]||
     !command.every(arg=>typeof arg==='string'&&!arg.includes('\0')))continue;
  if(extensions&&(!Array.isArray(extensions)||!extensions.every(ext=>/^\.[\w.+-]+$/.test(ext))))continue;
  if(!extensions&&!builtins.includes(id))continue;
  const [node,runner,,lease]=workspaceLauncher();
  const data=Buffer.from(JSON.stringify({lease,command,environment})).toString('base64url');
  formatters??=Object.fromEntries(builtins.map(key=>[key,{disabled:true}]));
  // Never give an untrusted project's environment or argv to the ACP
  // process or Node itself. The launcher installs them for the child only.
  formatters[id]={extensions,command:[node,runner,'formatter',data,'$FILE']};
 }
 return formatters??false;
}
