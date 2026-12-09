// Thin transport for the original Gloom local business services.
import {dispatchScheduled,runtimeState} from "./local-dispatch.mjs";
import {accountContext,createAutomationAccounts} from './automation-accounts.mjs';
import {createLocalTasks,taskMethods} from "./local-tasks.mjs";
import {createInterface} from "node:readline";
import {execFile} from "node:child_process";
import {promisify} from "node:util";
import {mkdir,realpath,lstat} from "node:fs/promises";
import {resolve,join,relative,isAbsolute,dirname,basename} from "node:path";
import {expandCustomCommandPrompt,createFileService,createMemoryService,createSkillsService,createCommandsService,createHooksService,AutomationRepo,AutomationService,getWorkspaceHash,setDataBaseDir} from "./upstream-services.mjs";
const profile=resolve(process.env.NATSUM_AUX_ROOT),workspace=resolve(process.argv[2]);
await mkdir(profile,{recursive:true,mode:0o700});
const accountOwners=await createAutomationAccounts(profile);
runtimeState.authorizeAutomation=(request,account)=>accountOwners.authorize(request,account);
setDataBaseDir(profile);
const tasks=createLocalTasks(workspace);
process.env.NATSUM_PROJECT_MEMORY_ROOT=join(workspace,".natsum/memories/projects");
const repo=new AutomationRepo();
const automation=new AutomationService(repo,async projectId=>({projectId,hostId:"local",workspacePath:workspace,additionalDirectories:[]}));
const services={file:createFileService(),memory:createMemoryService(),skills:createSkillsService({isDesktopRuntime:true}),commands:createCommandsService(),hooks:createHooksService()};
const schedulerListeners=new Set();
const launch=promisify(execFile);
const sendScheduler=data=>{for(const callback of schedulerListeners)callback({data});};
process.parentPort={on(event,callback){if(event==="message")schedulerListeners.add(callback);return this;},postMessage(message){
 if(message.type==="cron-dispatch-request")void repo.markRunOutcome(message.runId,"running").then(()=>dispatchScheduled(message))
  .then(async result=>{
   // 原调度器只负责认领/派发；完成结果由实际执行者回写，否则原运行记录一直停在运行中。
   await repo.markRunOutcome(message.runId,"succeeded");
   sendScheduler({type:"cron-dispatch-result",runId:message.runId,ok:true,...result});
  })
  .catch(async error=>{
   await repo.markRunOutcome(message.runId,"failed",error.message);
   sendScheduler({type:"cron-dispatch-result",runId:message.runId,ok:false,error:error.message,failureKind:"transient"});
  }).finally(async()=>{
   if(message.runId.includes(":manual:")){
    const run=await repo.getRun(message.runId);
    if(run)await repo.releaseManualClaim(message.automationId,run.workspaceKey);
   }
  });
 if(message.type==="offpeak-dispatch-request")sendScheduler({type:"offpeak-dispatch-result",offPeakTaskId:message.offPeakTaskId,ok:false,error:"当前没有启用远程闲时算力服务",failureKind:"permanent"});
 if(message.type==="scheduler-log" && message.level==="error")process.stderr.write(message.message+"\n");
}};
if(process.env.NATSUM_LOCAL_ORIGIN)await import("./upstream-scheduler.mjs");
const allowed=Object.fromEntries(Object.entries(services).map(([name,service])=>[name,Object.keys(service).filter(key=>typeof service[key]==="function")]));
allowed.file=allowed.file.filter(key=>!['createDefaultWorkspace','ensureConversationWorkspace','createScratchWorkspace'].includes(key));
allowed.tasks=taskMethods;
async function ownedPath(item){
 const roots=await Promise.all([workspace,profile].map(path=>realpath(path)));
 let current=resolve(item),suffix=[];
 for(;;){
  try{current=join(await realpath(current),...suffix.reverse());break;}
  catch(error){if(error.code!=="ENOENT")throw error;if((await lstat(current).catch(()=>null))?.isSymbolicLink())throw Error("Symbolic link target is unavailable");const parent=dirname(current);if(parent===current)throw error;suffix.push(basename(current));current=parent;}
 }
 if(!roots.some(root=>{const child=relative(root,current);return child==="" || (!child.startsWith("..")&&!isAbsolute(child));}))throw Error("Path is outside the active workspace and Natsum profile");
}
async function checkPaths(value){
 if(!value || typeof value!=="object")return;
 for(const [key,item] of Object.entries(value)){
  if(typeof item==="string" && /(?:path|directory|dir)$/i.test(key)){
   if(!isAbsolute(item))throw Error("An absolute workspace path is required");
   await ownedPath(item);
  }else if(Array.isArray(item) && /(?:paths|directories|dirs)$/i.test(key)){
   for(const path of item){if(typeof path!=="string" || !isAbsolute(path))throw Error("Invalid workspace path");await ownedPath(path);}
  }else if(typeof item==="object")await checkPaths(item);
 }
}
async function dispatch({service,method,args=[]}){
 await checkPaths(args);
 if(service==="commands" && ["writeCommandFile","updateCommandFile"].includes(method)){
  const name=args[0]?.config?.name;
  if(typeof name!=="string" || name.length>256 || name.includes("\\") || name.includes("\0") || name.replace(/^\//,"").split("/").some(part=>!part || part==="." || part===".."))throw Error("Invalid command name");
 }
 if(service==="runtime"&&method==="describe")return allowed;
 if(service==="runtime"&&method==="state")return {pendingApprovals:[...runtimeState.pending.values()],activeJobs:runtimeState.activeJobs,historyRevision:runtimeState.historyRevision};
 if(service==="tasks" && taskMethods.includes(method))return tasks(method,args);
 if(service==="platform" && ["openInFileManager","openExternalFile","openExternal"].includes(method)){
  const target=args[0];
  if(typeof target!=="string" || target.includes("\0"))throw Error("Invalid open target");
  if(method==="openExternal"){
   const url=new URL(target);
   if(!["https:","http:"].includes(url.protocol) || url.username || url.password)throw Error("Unsupported URL");
  }else await ownedPath(target);
  if(process.platform==="darwin")await launch("/usr/bin/open",[...(method==="openInFileManager"?["-R"]:[]),"--",target],{timeout:10000});
  else if(process.env.WSL_DISTRO_NAME && method!=="openExternal"){
   const result=await launch("wslpath",["-w",target],{timeout:3000});
   await launch("explorer.exe",[result.stdout.trim()],{timeout:10000});
  }else await launch("xdg-open",[target],{timeout:10000});
  return {success:true};
 }
 if(service==="runtime"&&method==="promptContext"){
  let prompt=args[0]?.prompt;
  if(typeof prompt!=="string" || prompt.length>1024*1024)throw Error("Invalid prompt");
  const slash=/^\/([^\s]+)(?:\s+([\s\S]*))?$/.exec(prompt.trim());
  if(slash){
   const listed=await services.commands.list({workspacePath:workspace});
   const command=listed.commands.find(row=>row.name.replace(/^\//,"")===slash[1] && row.enabled);
   if(command)prompt=expandCustomCommandPrompt({args:slash[2]||"",command:{content:command.prompt,metadata:{name:command.name.replace(/^\//,""),scope:command.scope==="project"?"project":"user",source:command.location?.source||"gloom",skills:[]}}}).prompt;
  }
  return services.skills.buildPromptContext({workspacePath:workspace,prompt});
 }
 if(service==="memory")await ownedPath(process.env.NATSUM_PROJECT_MEMORY_ROOT);
 if(service==="memory"&&method==="context"){
  const workspaceId=getWorkspaceHash(workspace),fileName="MEMORY.md";
  const filePath=join(process.env.NATSUM_PROJECT_MEMORY_ROOT,workspaceId,"memory",fileName);
  try{await ownedPath(filePath);return {filePath,...await services.memory.readProjectMemoryFile({workspaceId,fileName})};}
  catch{return {filePath,content:""};}
 }
 if(service==="hooks"&&method==="nativeSettings"){
  const loaded=await services.hooks.loadHooks({workspacePath:workspace,scope:"user"});
  const result={};
  if(!loaded.hooksEnabled)return result;
  for(const hook of loaded.hooks){
   if(!hook.enabled || hook.workspaceHook || hook.location?.scope!=="user")continue;
   const command=hook.type==="command" && typeof hook.shell==="string" ? {command:hook.shell,args:["-c",hook.command]} : {command:hook.command,...(hook.args?{args:hook.args}:{})};
   const entry={type:"command",...command,...(hook.timeout?{timeout:hook.timeout}:{}),...(hook.async?{async:true}:{}),...(hook.statusMessage?{statusMessage:hook.statusMessage}:{})};
   (result[hook.event]??=[]).push({...(hook.matcher?{matcher:hook.matcher}:{}),hooks:[entry]});
  }
  return result;
 }
 if(service==="automation"){
  const p=args[0] ?? {},scope={workspacePath:workspace};
  if(p.automationId)accountOwners.check(p.automationId,runtimeState.account);
  if(['createAutomation','updateAutomation'].includes(method)&&p.modelSelection?.providerId==='DeekSuck'&&!runtimeState.account)throw Error('请先登录 DeekSuck 后保存本站模型自动化');
  switch(method){
   case "listAllAutomations":case "listAutomations":return (await automation.list(scope)).filter(row=>accountOwners.allowed(row.automationId,runtimeState.account));
   case "createAutomation":{const row=await automation.create({...p,workspacePath:workspace});await accountOwners.bind(row,runtimeState.account);return row;}
   case "updateAutomation":{const row=await automation.update(p.automationId,p,scope);await accountOwners.bind(row,runtimeState.account);return row;}
   case "deleteAutomation":{const result=await automation.delete(p.automationId,scope);if(result)await accountOwners.remove(p.automationId);return result;}
   case "setAutomationEnabled":return automation.setEnabled(p.automationId,p.enabled,scope);
   case "pauseAutomation":return automation.pause(p.automationId,scope);
   case "restartAutomation":return automation.restart(p.automationId,scope);
   case "runAutomationNow":{
    if(!process.env.NATSUM_LOCAL_ORIGIN)throw Error("Natsum execution service is unavailable");
    const claimed=await automation.runNow(p.automationId,scope);
    if(!claimed)return {status:"duplicate"};
    // runNow 已原子认领，不能再丢给只扫描未认领任务的 scheduler-wake。
    // 复用原 repo 认领/结算规则，将这次认领直接交给同一个本地执行适配器。
    const {automation:row,run}=claimed;
    const heartbeat=setInterval(()=>void repo.touchManualClaim(row.automationId,row.workspaceKey).catch(()=>{}),60000);
    void repo.markRunOutcome(run.runId,"running")
     .then(()=>dispatchScheduled({...row,runId:run.runId}))
     .then(async result=>{
      await repo.markManualRunDispatched({runId:run.runId,sessionId:result.sessionId,dispatchedAt:Date.now()});
      await repo.markRunOutcome(run.runId,"succeeded");
     })
     .catch(async error=>{
      await repo.markRunDispatch({runId:run.runId,dispatchStatus:"failed_to_dispatch",error:error.message});
      await repo.markRunOutcome(run.runId,"failed",error.message);
     })
     .finally(async()=>{clearInterval(heartbeat);await repo.releaseManualClaim(row.automationId,row.workspaceKey);});
    return {status:"queued"};
   }
   case "listAutomationRuns":return automation.listRuns(p.automationId,scope);
   case "deleteAutomationRun":{
    const run=await repo.getRun(p.runId);
    if(run)accountOwners.check(run.automationId,runtimeState.account);
    return automation.deleteRun(p.runId,scope);
   }
  }
 }
 if(!allowed[service]?.includes(method)||typeof services[service]?.[method]!=="function")throw Error("Unsupported local service operation");
 return services[service][method](...args);
}
for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
 let request;
 try{
  request=JSON.parse(line);
  runtimeState.account=accountContext(request.account);
  const value=request.op==='account'?{updated:true}:await dispatch(request);
  process.stdout.write(JSON.stringify({id:request.id,ok:true,value:value instanceof Uint8Array?{__natsumBytes:Buffer.from(value).toString("base64")}:value??null})+"\n");
 }catch(error){process.stdout.write(JSON.stringify({id:request?.id,ok:false,error:{code:"local_service_error",message:error.message}})+"\n");}
}


sendScheduler({type:"scheduler-dispose"});
