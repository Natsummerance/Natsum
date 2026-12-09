import {lazy,Suspense,useEffect,useMemo,useRef,useState,useSyncExternalStore} from "react";
import {Button} from "../../ui/src/components/ui/button.js";
import {Input} from "../../ui/src/components/ui/input.js";
import {Textarea} from "../../ui/src/components/ui/textarea.js";
import {WorkflowTimeline} from "../../ui/src/components/workflow-timeline/WorkflowTimeline.js";
import {buildWorkflowTimeline} from "../../ui/src/components/workflow-timeline/timeline-model.js";
import {SavedWorkflowCard} from "../../ui/src/settings/saved-workflows/SavedWorkflowCard.js";
import {SavedWorkflowMetaForm,type SavedWorkflowMetaDraft} from "../../ui/src/settings/saved-workflows/SavedWorkflowMetaForm.js";
import {argsDeclarationToRows,rowsToArgsDeclaration} from "../../ui/src/settings/saved-workflows/savedWorkflowArgsForm.js";
import {stringify as yaml} from "yaml";
import type {NatsumSelection} from "./natsum-model-service.js";
import {download,err,example,repository,type Inspection,type Meta,type NatsumWorkflowChat} from "./natsum-workflow-store.js";
export type {NatsumWorkflowChat};
const PresetBoards=lazy(()=>import("./natsum-workflow-presets.js"));

function Metadata({inspection,replace}:{inspection:Inspection;replace:(source:string)=>void}){
 const meta=inspection.meta!,from=(meta:Meta):SavedWorkflowMetaDraft=>({description:meta.description,whenToUse:meta.whenToUse||"",rows:argsDeclarationToRows(meta.args)});
 const [draft,set]=useState(()=>from(meta)),rows=rowsToArgsDeclaration(draft.rows);
 const original=from(meta),dirty=JSON.stringify(draft)!==JSON.stringify(original);
 return <SavedWorkflowMetaForm draft={draft} rowErrors={rows.ok?{}:rows.errors} descriptionError={!draft.description.trim()}
   dirty={dirty} saving={false} onDescriptionChange={v=>set({...draft,description:v})}
   onWhenToUseChange={v=>set({...draft,whenToUse:v})}
   onRowChange={(key,p)=>set({...draft,rows:draft.rows.map(r=>r.key===key?{...r,...p}:r)})}
   onRowAdd={()=>set({...draft,rows:[...draft.rows,{key:crypto.randomUUID(),name:"",type:"string",required:false,description:"",defaultText:""}]})}
   onRowRemove={key=>set({...draft,rows:draft.rows.filter(r=>r.key!==key)})}
   onDiscard={()=>set(original)} onSave={()=>{
     if(!rows.ok||!draft.description.trim())return;
     const metadata={description:draft.description,...(draft.whenToUse?{whenToUse:draft.whenToUse}:{}),...(rows.args?{args:rows.args}:{})};
     // Gloom's saved-workflow frontmatter format; keep the script body byte-for-byte.
     replace("/* gloom-workflow\n"+yaml(metadata)+"*/\n"+inspection.script);
   }}/>;
}

export function NatsumWorkflowPanel({chat,workspace="local",selection=null,executor="auto"}:{
 chat:NatsumWorkflowChat;workspace?:string;selection?:NatsumSelection|null;executor?:string}){
 const store=useMemo(()=>repository(chat,workspace),[chat,workspace]);
 const {data,notice,busy,checking,inspection,ready}=useSyncExternalStore(store.subscribe,store.getSnapshot);
 const current=useSyncExternalStore(chat.subscribe,chat.getSnapshot);
 const [workspaceAccess,grant]=useState(false),[commandAccess,grantCommand]=useState(false),[historyId,setHistoryId]=useState(""),[deleteTarget,remove]=useState("");
 const file=useRef<HTMLInputElement|null>(null),sourceBox=useRef<HTMLTextAreaElement|null>(null);
 const history=data.history.filter(item=>item.sessionId===current.sessionId);
 const latest=history[0],run=history.find(r=>r.id===historyId)||latest;
 const model=useMemo(()=>run?.graph?buildWorkflowTimeline(run.graph,run.runs?.runs[0]):undefined,[run]);
 const preview=useMemo(()=>inspection?.graph?buildWorkflowTimeline(inspection.graph,undefined):undefined,[inspection]);
 const locked=busy||!ready;
 const needsRead=Boolean(inspection?.operations?.some(op=>op!=="run")||inspection?.artifacts?.some(a=>a.kind==="file"));
 const needsCommands=Boolean(inspection?.commands?.length);
 useEffect(()=>{grant(false);grantCommand(false);},[data.source,workspace]);
 const start=(quick:boolean)=>{setHistoryId("");void store.start(quick,selection,executor,workspaceAccess||commandAccess,commandAccess);grant(false);grantCommand(false);};
 const choose=(source:string,name:string)=>{store.change(source,name);store.setData({argText:"{}"});void store.inspect();};
 return <section data-testid="natsum-workflow-panel" className="flex min-h-0 flex-col gap-4 p-2">
  <nav className="flex flex-wrap gap-2" aria-label="工作流视图">
    <Button variant={data.tab==="quick"?"secondary":"ghost"} onClick={()=>store.setData({tab:"quick"})}>顺序步骤</Button>
    <Button variant={data.tab==="library"?"secondary":"ghost"} data-testid="natsum-workflow-library" onClick={()=>store.setData({tab:"library"})}>Gloom 工作流库</Button>
  </nav>
  {notice&&<p role="status" data-testid="natsum-workflow-notice" className="text-ui-sm text-foreground-subtle">{notice}</p>}
  {data.tab==="quick"?<>
   <p className="text-ui-sm text-foreground-subtle">步骤依次进入当前会话，每一步可以参考前面的答复。草稿自动保存在当前工作区。</p>
   {data.steps.map((step,i)=><div key={step.id} className="space-y-1">
    <label className="text-ui-sm">{step.label}<Textarea disabled={locked} value={step.prompt} onChange={e=>store.setData({steps:data.steps.map((s,n)=>n===i?{...s,prompt:e.target.value}:s)})}/></label>
    {data.steps.length>1&&<Button size="sm" variant="ghost" disabled={locked} onClick={()=>store.setData({steps:data.steps.filter(s=>s!==step)})}>删除步骤</Button>}
   </div>)}
   <div className="flex flex-wrap gap-2"><Button size="sm" variant="outline" disabled={locked||data.steps.length>=8} onClick={()=>store.setData({steps:[...data.steps,{id:crypto.randomUUID(),label:"步骤 "+(data.steps.length+1),prompt:""}]})}>添加步骤</Button>
   <Button size="sm" disabled={locked||!current.ready||data.steps.some(s=>!s.prompt.trim())} onClick={()=>start(true)}>开始顺序执行</Button></div>
  </>:<>
   <header className="flex items-center justify-between gap-2"><div><h3 className="font-semibold">已保存的工作流</h3><p className="text-ui-sm text-foreground-subtle">定义、草稿与最近 24 次运行保存在此浏览器的当前工作区。可导出到其他设备。</p></div>
     <Button size="sm" variant="outline" disabled={locked} data-testid="natsum-workflow-import" onClick={()=>file.current?.click()}>导入 .dwf.ts</Button></header>
   <input ref={file} hidden type="file" accept=".ts,.dwf.ts,text/plain" data-testid="natsum-workflow-file" onChange={async e=>{
      const f=e.target.files?.[0];e.target.value="";if(!f)return;
      if(!f.name.endsWith(".dwf.ts")||f.size>128*1024){store.notice("请选择不超过 128 KiB 的 .dwf.ts 文件");return;}
      try{choose(await f.text(),f.name.slice(0,-7));}catch(error){store.notice(err(error));}
   }}/>
   {data.saved.length>0&&<div className="grid gap-2 sm:grid-cols-2">{data.saved.map(item=>{
     const entry={name:item.name,scope:"project" as const,path:item.name+".dwf.ts",description:item.meta?.description||item.name,
       whenToUse:item.meta?.whenToUse,args:item.meta?.args};
     return <SavedWorkflowCard key={item.name} entry={entry} busy={locked} now={Date.now()} lastRun={undefined}
      onOpen={()=>choose(item.source,item.name)} onRevise={()=>{choose(item.source,item.name);sourceBox.current?.focus();}}
      onRun={()=>{choose(item.source,item.name);store.notice("请核对参数与模型，然后点击「运行已检查的定义」。");}}
      onCopyPath={()=>{void navigator.clipboard.writeText(entry.path).catch(()=>store.notice(entry.path));}}
      onDelete={()=>remove(item.name)}/>;
   })}</div>}
   {deleteTarget&&<div className="flex items-center gap-2"><span>从本地工作流库移除 {deleteTarget}？</span>
    <Button variant="outline" onClick={()=>remove("")}>保留</Button>
    <Button onClick={()=>{void store.remove(deleteTarget);remove("");}}>确认移除</Button></div>}
   <label className="text-ui-sm">定义名称<Input aria-label="定义名称" data-testid="natsum-workflow-name" disabled={locked} value={data.name} onChange={e=>store.setData({name:e.target.value})}/></label>
   <label className="text-ui-sm">Gloom 定义<Textarea ref={sourceBox} className="min-h-48 font-mono" data-testid="natsum-workflow-source" disabled={locked} value={data.source} onChange={e=>store.change(e.target.value)} spellCheck={false}/></label>
   <div className="flex flex-wrap gap-2">
    <Button variant="outline" size="sm" disabled={locked||checking} data-testid="natsum-workflow-inspect" onClick={()=>void store.inspect()}>{checking?"检查中…":"检查定义"}</Button>
    <Button variant="outline" size="sm" disabled={locked||checking} data-testid="natsum-workflow-save" onClick={()=>void store.save()}>保存定义</Button>
    <Button variant="ghost" size="sm" onClick={()=>download((data.name||"workflow")+".dwf.ts",data.source)}>导出定义</Button>
    <Button variant="ghost" size="sm" disabled={locked} onClick={()=>choose(example,"review")}>载入双角色示例</Button></div>
   {inspection&&<div className="space-y-3" data-testid="natsum-workflow-inspection">
    <p role="status">{inspection.ok?"原版编译与分析通过": "定义不能执行"}{inspection.meta?.description&&" · "+inspection.meta.description}</p>
    {inspection.diagnostics.map((d,i)=><p key={i} className="text-ui-sm text-destructive">{d.line}:{d.column}　{d.message}</p>)}
    {inspection.meta&&<details><summary className="cursor-pointer">编辑说明与参数声明</summary>
      <Metadata key={inspection.digest} inspection={inspection} replace={source=>{store.change(source);void store.save();}}/></details>}
    {preview&&<details><summary className="cursor-pointer">执行前因果图</summary><WorkflowTimeline model={preview}/></details>}
    {inspection.ok&&<>
     <label className="text-ui-sm">本次参数（JSON，可省略有默认值的项）<Textarea value={data.argText} disabled={locked} data-testid="natsum-workflow-args"
       onChange={e=>store.setData({argText:e.target.value})} className="min-h-14 font-mono" spellCheck={false}/></label>
     {needsRead&&<label className="flex items-center gap-2 text-ui-sm">
      <input type="checkbox" data-testid="natsum-workflow-read-consent" checked={workspaceAccess} disabled={locked} onChange={e=>grant(e.target.checked)}/>允许本次直接读取当前工作区（仍受会话权限约束）</label>}
     {needsCommands&&<label className="flex items-center gap-2 text-ui-sm"><input type="checkbox" data-testid="natsum-workflow-command-consent" checked={commandAccess} disabled={locked} onChange={e=>grantCommand(e.target.checked)}/>允许本次在当前工作区运行只读命令 {inspection.commands!.join("、")}</label>}
     <p className="text-ui-sm text-foreground-subtle">角色使用各自的对话上下文，由当前工作台依次执行；工具权限和审批沿用本会话。
       {inspection.modelReferences?.length?"　脚本指定模型："+inspection.modelReferences.map(r=>r.name).join("、"):""}</p>
     <Button data-testid="natsum-workflow-launch" disabled={locked||Boolean(inspection.askCount&&!current.ready)||
        (needsRead&&!workspaceAccess)||(needsCommands&&!commandAccess)} onClick={()=>start(false)}>运行已检查的定义</Button>
    </>}
   </div>}
  </>}
  {busy&&<Button variant="outline" data-testid="natsum-workflow-stop" onClick={()=>store.stop()}>停止工作流</Button>}
  {!!history.length&&<section className="space-y-2 border-t border-border pt-3">
   <label className="text-ui-sm">运行历史 <select aria-label="运行历史" value={run?.id} onChange={e=>setHistoryId(e.target.value)}>
    {history.map(h=><option key={h.id} value={h.id}>{h.name} · {new Date(h.started).toLocaleString()} · {h.status}</option>)}</select></label>
   <p role="status" data-testid="natsum-workflow-status">{run?.status}</p>
   {model&&<WorkflowTimeline model={model}/>}
   {run?.result!==undefined&&<details open><summary>最终结果</summary><pre data-testid="natsum-workflow-result" className="max-h-52 overflow-auto whitespace-pre-wrap break-words">{typeof run.result==="string"?run.result:JSON.stringify(run.result,null,2)}</pre></details>}
   {!!run?.presets?.length&&<Suspense fallback={<p>载入工作流看板…</p>}><PresetBoards presets={run.presets}/></Suspense>}
   {run?.reports.map((r,i)=><details key={i}><summary>报告 {i+1}</summary><pre className="max-h-40 overflow-auto whitespace-pre-wrap">{JSON.stringify(r,null,2)}</pre></details>)}
   {run?.files.map(f=><Button size="sm" variant="outline" key={f.record.id+f.record.version} onClick={()=>{
     const bytes=f.base64?Uint8Array.from(atob(f.base64),c=>c.charCodeAt(0)):f.text||"";
     download(f.record.kind==="markdown"?f.record.id+".md":f.record.sourcePath||f.record.id,bytes,f.record.contentType);
   }}>下载 {f.record.title||f.record.id} · v{f.record.version}</Button>)}
  </section>}
 </section>
}

