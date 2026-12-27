import {randomUUID} from 'node:crypto';
import {existsSync,lstatSync,readdirSync,realpathSync} from 'node:fs';
import {basename,dirname,join} from 'node:path';
import {pathToFileURL} from 'node:url';
import {approve,requestCancelled} from '../native-runtime.mjs';

// RPC 没有 TUI 的 /trust。复用同一版本 Pi 的原生 trust store，保留父目录
// 继承和原生文件锁，只在当前 agent-dir 对当前工作区写入明确的选择。
async function nativeTrust(cli){
 const dir=dirname(realpathSync(cli));
 const dist=basename(dir)==='bundle'?dirname(dir):dir;
 return import(pathToFileURL(join(dist,'core/trust-manager.js')).href);
}

// Pi 的 --no-approve 同时禁用项目扩展和 Markdown 资源。仅把本项目
// 目录中真实的静态文件交回原生加载器，不能沿符号链接发现外部文件。
function staticResources(workspace){
 const flags=[];
 const visit=(dir,option,root)=>{
  if(!lstatSync(dir,{throwIfNoEntry:false})?.isDirectory())return;
  const entries=readdirSync(dir,{withFileTypes:true});
  if(option==='--skill'&&entries.some(e=>e.name==='SKILL.md'&&e.isFile())){
   flags.push(option,join(dir,'SKILL.md'));return;
  }
  for(const item of entries){
   if(item.name.startsWith('.')||item.name==='node_modules')continue;
   const path=join(dir,item.name);
   if(root&&item.isFile()&&item.name.endsWith('.md'))flags.push(option,path);
   if(option==='--skill'&&item.isDirectory())visit(path,option,false);
  }
 };
 for(const dir of ['.pi','.agents']){
  const folder=join(workspace,dir);
  if(!lstatSync(folder,{throwIfNoEntry:false})?.isDirectory())continue;
  visit(join(folder,'skills'),'--skill',true);
  if(dir==='.pi')visit(join(folder,'prompts'),'--prompt-template',true);
 }
 return flags;
}

export async function projectTrust(cli,data){
 const {runtime}=data;
 const workspace=realpathSync(runtime.workspace);
 const {ProjectTrustStore,hasTrustRequiringProjectResources}=await nativeTrust(cli);
 const store=new ProjectTrustStore(runtime.profile);
 const local=!runtime.remoteClient&&!runtime.planMode&&!runtime.parentWorkflowSession;
 const mayGrant=local&&runtime.permission==='danger-full-access';
 let trusted=store.get(workspace)===true,reply;
 const match=runtime.operation!=='initialize'&&/^\/trust(?:\s+([\s\S]+))?$/.exec(data.messages.at(-1).content.trim());
 if(match){
  if(!local)throw Error('请在本机普通会话中管理 Pi 项目信任');
  const arg=match[1]?.trim();
  if(arg&&!['on','off'].includes(arg))throw Error('请使用 /trust、/trust on 或 /trust off');
  const grant=arg?arg==='on':!trusted;
  if(grant&&!mayGrant)throw Error('授予项目配置执行权限需要本机完全访问模式');
  if(grant===trusted)reply=trusted?'Pi 已信任此项目。':'Pi 尚未信任此项目。';
  else{
   const accepted=await approve({id:'pi-trust-'+randomUUID(),name:'workspace/trust',
    summary:grant?'信任此项目的 Pi 配置？':'撤销 Pi 对此项目的信任？',
    preview:workspace+'\n'+(grant
     ?'Pi 将在当前原生配置中持续信任此目录。本机完全访问时，项目设置、扩展和 MCP 服务可在本机执行命令。可用 /trust off 撤销。'
     :'Pi 将停止加载此项目的设置、扩展和 MCP 服务。已执行的命令不会被撤销。')});
   if(!accepted||requestCancelled())reply='Pi 项目信任未更改。';
   else{
    store.set(workspace,grant);
    trusted=store.get(workspace)===true;
    if(trusted!==grant)throw Error('Pi 未应用信任设置');
    reply=trusted?'Pi 已信任此项目。':'已撤销 Pi 对此项目的信任。';
   }
  }
 }
 // 已保存的信任不改变当前会话权限。计划模式、远程控制和只读目录
 // 一律不执行项目级配置，回到本机完全访问后自动沿用原生决定。
 const enabled=trusted&&mayGrant;
 return {enabled,reply,
  flags:()=>enabled?['--approve']:['--no-approve',...staticResources(workspace)],
  commands(result,{desktopMenu}={}){
   const commands=result.commands.filter(row=>row.name!=='trust');
   // 查询菜单不会重启一个正在工作的 RPC 进程。桌面查看从 Pocket
   // 刚操作过的会话时，只显示已有信任选择，实际修改仍按当轮判断。
   const desktop=(desktopMenu??!runtime.remoteClient)&&!runtime.planMode&&!runtime.parentWorkflowSession;
   if(desktop&&(trusted||runtime.permission==='danger-full-access'&&hasTrustRequiringProjectResources(workspace))){
    commands.push({name:'trust',description:trusted?'撤销 Pi 对本项目的信任':'审核 Pi 项目信任范围',source:'native'});
   }
   return {...result,commands};
  }};
}
