// cc-switch 式供应商目标解析（Claude Code / Codex 内置内核）。
// 与 backend/natsum-service/cc_switch.py 行为等价：data_root 下持久化的选择决定
// 内核的模型流量去向；每次启动时按解析结果重新物化内核自己的 profile 配置
// （Claude 的 settings.json env、Codex 的 config.toml），与 cc-switch 写
// ~/.claude/settings.json 与 ~/.codex/config.toml 的做法一致。
// 没有选择或状态文件不可读时默认 relay（deeksuck-omlx 前端接入的本机中转）。
import {mkdirSync, readFileSync, renameSync, writeFileSync} from 'node:fs';
import {createHash} from 'node:crypto';
import {dirname, join} from 'node:path';

function readState(file){
 try{
  const state=JSON.parse(readFileSync(file,'utf8'));
  return state&&typeof state==='object'&&!Array.isArray(state)?state:null;
 }catch{return null;}
}

function selectedTarget(kernel){
 const file=process.env.NATSUM_CC_SWITCH_FILE;
 if(file){
  const state=readState(file);
  const id=state?.selections?.[kernel];
  const rows=Array.isArray(state?.custom?.[kernel])?state.custom[kernel]:[];
  const custom=rows.find(row=>row&&row.id===id&&id!=='official'&&id!=='deeksuck-omlx');
  if(custom&&typeof custom.baseUrl==='string'&&/^https?:\/\//.test(custom.baseUrl))
   return {mode:'custom',baseUrl:custom.baseUrl.replace(/\/+$/,''),apiKey:typeof custom.apiKey==='string'?custom.apiKey:''};
  if(id==='official')return {mode:'official',baseUrl:'',apiKey:''};
 }
 return {mode:'relay',baseUrl:'',apiKey:''};
}

export function ccSwitchTarget(kernel){
 const target=selectedTarget(kernel),expected=process.env.NATSUM_CC_SWITCH_DIGEST;
 if(expected){
  const snapshot=JSON.stringify([target.mode,target.baseUrl,target.apiKey]);
  if(createHash('sha256').update(snapshot).digest('hex')!==expected)
   throw Error('供应商在内核启动期间已切换，请重新发送');
 }
 return target;
}

function readJson(file){
 try{
  const value=JSON.parse(readFileSync(file,'utf8'));
  return value&&typeof value==='object'&&!Array.isArray(value)?value:{};
 }catch{return {};}
}

function writeJson(file,value){
 mkdirSync(dirname(file),{recursive:true});
 const temp=file+'.tmp-'+process.pid;
 writeFileSync(temp,JSON.stringify(value,null,2)+'\n');
 renameSync(temp,file);
}

// target 来自 ccSwitchTarget；baseUrl/apiKey 为调用方解析出的实际中转值
// （relay 模式由 runner 传入 NATSUM_OPENAI_BASE_URL/NATSUM_OPENAI_API_KEY）。
export function ccSwitchProfile(kernel,profile,target,baseUrl='',apiKey=''){
 if(!profile||!target)return;
 const official=target.mode==='official';
 const base=official?'':(target.mode==='custom'?target.baseUrl:String(baseUrl).replace(/\/+$/,''));
 const key=official?'':(target.mode==='custom'?target.apiKey:String(apiKey||''));
 if(target.mode==='relay'&&!base)return; // 逐次运行的中转地址未知时保留旧文件，runner 启动后必会覆盖。
 if(kernel==='claude'){
  const file=join(profile,'settings.json');
  const settings=readJson(file);
  const env=settings.env&&typeof settings.env==='object'&&!Array.isArray(settings.env)?{...settings.env}:{};
  for(const name of ['ANTHROPIC_BASE_URL','ANTHROPIC_AUTH_TOKEN','ANTHROPIC_API_KEY'])delete env[name];
  if(!official){
   env.ANTHROPIC_BASE_URL=base;
   if(key){env.ANTHROPIC_AUTH_TOKEN=key;env.ANTHROPIC_API_KEY=key;}
  }
  settings.env=env;
  writeJson(file,settings);
  return;
 }
 const file=join(profile,'config.toml');
 let lines=[];
 try{lines=readFileSync(file,'utf8').split('\n');}catch{}
 const kept=[];let skipping=false;
 for(const line of lines){
  const stripped=line.trim();
  if(stripped.startsWith('[')){skipping=stripped==='[model_providers.natsum]';if(!skipping)kept.push(line);continue;}
  if(skipping)continue;
  if(/^model_provider\s*=/.test(stripped))continue;
  kept.push(line);
 }
 if(!official){
  const url=base.endsWith('/v1')?base:base+'/v1';
  kept.unshift('model_provider = "natsum"');
  kept.push('','[model_providers.natsum]','name = "Natsum"','base_url = '+JSON.stringify(url),
   ...(target.mode==='custom'&&!key?[]:['env_key = "NATSUM_OPENAI_API_KEY"']),'wire_api = "responses"','supports_websockets = false',
   'request_max_retries = 0','stream_max_retries = 0','');
 }
 mkdirSync(profile,{recursive:true});
 const temp=file+'.tmp-'+process.pid;
 const text=kept.join('\n');
 writeFileSync(temp,text.endsWith('\n')||!text?text:text+'\n');
 renameSync(temp,file);
}
