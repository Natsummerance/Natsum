import { useCallback, useEffect, useRef, useState } from "react";
import { mountLogin, type DeekSuckUser } from "./deeksuck/login.js";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../ui/src/components/ui/dialog.js";
import { Button } from "../../ui/src/components/ui/button.js";
import {natsumPath,localValue} from "./natsum-chat.js";
import {SettingsGroupCard,SettingsRow} from "../../ui/src/settings/SettingsPageParts.js";
import type {Runtime} from "./natsum-offline.js";

type RemoteState={enabled:boolean;online:boolean;owner?:{id:number;username:string};deviceName:string;deviceId?:string;reason?:string|null};
async function remoteState(params:object):Promise<RemoteState> {
  const state=await localValue<RemoteState>("remote",params);
  if(typeof state?.enabled!=="boolean"||typeof state.online!=="boolean"||typeof state.deviceName!=="string")throw Error("远控服务返回了无效状态");
  return state;
}
function RemoteStatus({open,runtime}:{open:boolean;runtime?:Runtime}) {
  const [state,setState]=useState<RemoteState>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const revision=useRef(0);
  useEffect(()=>{
    if(!open)return;
    let disposed=false,reading=false,timer:ReturnType<typeof setTimeout>;
    async function read(){
      if(reading||disposed)return;reading=true;clearTimeout(timer);
      const version=revision.current;
      try{const next=await remoteState({op:"status"});if(!disposed&&version===revision.current){setState(next);setError("");}}
      catch(reason){if(!disposed&&version===revision.current)setError(reason instanceof Error?reason.message:"远控状态读取失败");}
      finally{reading=false;}
      if(!disposed)timer=setTimeout(()=>void read(),2000);
    }
    const refresh=()=>void read();
    window.addEventListener("natsum:remote-status-changed",refresh);
    void read();
    return()=>{disposed=true;clearTimeout(timer);window.removeEventListener("natsum:remote-status-changed",refresh);};
  },[open]);
  async function change(op:"enable"|"disable") {
    const selection=runtime?.models.getSelection();
    if(op==="enable"&&selection?.provider!=="DeekSuck"){setError("请先选择 DeekSuck 模型，再启用远控。");return;}
    setBusy(true);setError("");
    const version=++revision.current;
    try{const next=await remoteState({op,...(op==="enable"?{provider:"DeekSuck",model:selection?.id}:{})});if(version===revision.current)setState(next);}
    catch(reason){setError(reason instanceof Error?reason.message:"远控状态未更新");}
    finally{setBusy(false);}
  }
  return <section className="space-y-2" data-testid="natsum-remote-status">
    <h3 className="text-ui-base font-medium">同账号 Pocket 远控</h3>
    <SettingsGroupCard>
      <SettingsRow label="连接状态" control={<span data-testid="natsum-remote-online">{error?"状态未知":state ? state.online?"在线":state.enabled?"连接中":"未连接" : "正在读取…"}</span>}/>
      <SettingsRow label="所属账号" control={<span className="break-all">{state?.owner?.username??"尚未绑定"}</span>}/>
      <SettingsRow label="设备名称" control={<span className="break-all">{state?.deviceName??"—"}</span>}/>
    </SettingsGroupCard>
    {state?.reason&&<p className="text-ui-sm text-foreground-subtle" role="status">{state.reason}</p>}
    {error&&<p className="text-ui-sm text-destructive" role="alert">{error}</p>}
    <div className="flex justify-end"><Button variant="outline" size="sm" disabled={busy||!state} data-testid="natsum-remote-toggle" onClick={()=>void change(state?.enabled?"disable":"enable")}>
      {state?.enabled?"停用远控":"启用远控"}
    </Button></div>
  </section>;
}

async function account(action: string, payload = {}) {
  const response = await fetch(natsumPath("/natsum-files/v1/natsum/auth/" + action), {
    method: "POST", cache: "no-store", credentials: "same-origin", redirect: "error",
    headers: {"Content-Type": "application/json", "X-Natsum-Intent": "1"},
    body: JSON.stringify(payload), signal: AbortSignal.timeout(45000),
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body?.error?.message ?? "DeekSuck 连接失败");
  return body.value;
}
function LoginForm({onUser,initialize,onInitialize}: {onUser:(user:DeekSuckUser)=>void;initialize:boolean;onInitialize:(value:boolean)=>void}) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = host.current!;
    mountLogin(node, async(path,init)=>{
      const value=await account(path.slice("/api/".length),init.body);
      if(path==="/api/setup")onInitialize(false);
      return value;
    },onUser,{initialize});
    return () => node.replaceChildren();
  }, [onUser,initialize,onInitialize]);
  return <div ref={host}/>;
}

export function AccountDialog({ open, onOpenChange, user, onUser, onChanged, runtime }: {
  open: boolean; onOpenChange: (open: boolean) => void; user?: DeekSuckUser; onUser: (user?: DeekSuckUser) => void;
  onChanged?: () => Promise<void>;
  runtime?:Runtime;
}) {
  const [initialize,setInitialize]=useState(false);
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  const changeUser=useCallback(async(next?:DeekSuckUser)=>{
    onUser(next);
    try{await onChanged?.();}
    catch{setNotice("账号状态已更新，模型目录刷新失败。请在模型设置中刷新后重试。");}
  },[onUser,onChanged]);
  const run=useCallback(async(action:"session"|"logout")=>{
    setBusy(true);
    setNotice("");
    try {
      const data = await account(action);
      await changeUser(data.user);setInitialize(data.needsInitialization===true);
      if (action === "session" && !data.authenticated) setNotice("未找到可关联的本站会话，请登录。");
    } catch (error) { setNotice(error instanceof Error ? error.message : "账号服务不可用"); }
    finally { setBusy(false); }
  },[changeUser]);
  useEffect(()=>{if(open&&!user)void run("session");},[open,user,run]);
  return <Dialog open={open} onOpenChange={next => {setNotice(""); onOpenChange(next);}}>
    <DialogContent className="natsum-account">
      <DialogTitle>DeekSuck 账号</DialogTitle>
      <DialogDescription>{user ? user.username + " · 退出也会结束关联的 DeekSuck 网站会话。" : "本地工作区可直接使用。登录后可选择 DeekSuck 模型，并查询余额、套餐和用量。"}</DialogDescription>
      {!user && <LoginForm onUser={changeUser} initialize={initialize} onInitialize={setInitialize}/>}
      {open && user && <RemoteStatus open={open} runtime={runtime}/>}
      {notice && <p role="status">{notice}</p>}
      <Button variant="outline" disabled={busy} onClick={() => void run(user ? "logout" : "session")}>
        {user ? "退出 DeekSuck" : "关联 Deeksuck 已登录的账号"}
      </Button>
    </DialogContent>
  </Dialog>;
}
