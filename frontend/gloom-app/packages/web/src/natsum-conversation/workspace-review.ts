import type {LocalSnapshot} from "../../../ui/src/v4/NatsumConversation.js";
import type {Session} from "./contract.js";
import {localValue} from "../natsum-workspace.js";

type HookView=Pick<LocalSnapshot,"workspaceHookAdmission"|"pendingInteractions"|"workspaceHooksPresent">;
const decisions=new Set(["requestWorkspaceHookReview","toggleWorkspaceHookReviewItem","respondWorkspaceHookReview","revokeWorkspaceHookTrust"]);

function sharedContextImport(session:Session,title?:string):LocalSnapshot["sharedContextImport"] {
  const ledger=session.nativeLedger??session.nativeImport;
  if(ledger?.source!=="sharedContext")return;
  const source=ledger.provenance as {contextId?:string;shareUrl?:string;status?:string}|undefined;
  if(!source?.contextId||!source.shareUrl||source.status==="discarded")return;
  try{
    const url=new URL(source.shareUrl);
    if(!/^https?:$/.test(url.protocol)||url.username||url.password||url.hash||url.search||
       !/^\/cn\/share\/[^/]+$/.test(url.pathname))return;
  }catch{return;}
  // 网络在服务接收前断开时，桌面仍会保存失败的用户轮。没有任何内核输出就不能消耗引用。
  const attached=session.turns.some(t=>t.sharedContextRefs?.some(ref=>ref.context_id===source.contextId) &&
    (t.state!=="failed" || t.firstToken!==undefined || t.usage || t.tools?.length || t.answer || t.reasoning));
  return {contextId:source.contextId,shareUrl:source.shareUrl,title:title||source.shareUrl,
    status:attached||source.status==="attached"?"attached":source.status==="reserved"?"reserved":"pending"};
}

export function workspaceReview(workspacePath:string,validate:(sid:string)=>boolean,changed:()=>void){
  let owner:string|undefined,state:HookView={},version=0;
  async function refresh(sessionId:string){
    const check=++version;
    if(sessionId!==owner){state={};owner=sessionId;}
    try{
      const result=await localValue<HookView & {hooks?: {workspaceHook?: unknown}[]}>("gloom",{service:"hooks",method:"loadHooks",args:[{sessionId,workspacePath,scope:"all"}]});
      if(check!==version||!validate(sessionId))return;
      state={workspaceHookAdmission:result.workspaceHookAdmission,pendingInteractions:result.pendingInteractions,
        workspaceHooksPresent:Boolean(result.workspaceHookAdmission||result.hooks?.some(hook=>hook.workspaceHook))};
      changed();
    }catch(error){
      if(check===version&&validate(sessionId))console.warn("[natsum-hooks]",error instanceof Error?error.name:"unavailable");
    }
  }
  return {
    refresh,applies:(type:string)=>decisions.has(type),
    snapshot(session:Session,title?:string){
      return {...(session.id===owner?state:{}),sharedContextImport:sharedContextImport(session,title)};
    }
  };
}
