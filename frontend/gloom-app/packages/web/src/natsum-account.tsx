// Deeksuck 账号入口对话框。
// 登录/注册表单复用原生 Gloom 登录布局与交互（对照 references/gloom packages/ui/src/login/LoginApiKeyForm.tsx
// 与 WelcomeScreen.tsx LoginPanel）：Label+Input 字段组、destructive Alert 报错、
// 主按钮提交，次按钮切换登录与注册。
// 桌面账号复用 Pocket 设备状态，手机账号由站点管理。
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ArrowUpRight, Eye, EyeOff, LoaderCircle, TriangleAlertIcon } from "lucide-react";
import { Alert, AlertDescription } from "../../ui/src/components/ui/alert.js";
import { Button } from "../../ui/src/components/ui/button.js";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../ui/src/components/ui/dialog.js";
import { Input } from "../../ui/src/components/ui/input.js";
import { Label } from "../../ui/src/components/ui/label.js";
import { Switch } from "../../ui/src/components/ui/switch.js";
import { localValue, natsumPath } from "./natsum-chat.js";
import type { Root } from "@gloom/ui";
import type { Runtime } from "./natsum-offline.js";

type RemoteState={direct?:boolean;failed?:boolean;pocketUrl?:string;enabled:boolean;online:boolean;owner?:{id:number;username:string};deviceName:string;deviceId?:string;reason?:string|null};

// Deeksuck 用户投影：与后端 deeksuck_auth.public_user 契约一致（id/username/role）。
// 原类型声明在 deeksuck/login.d.ts；该文件随 mountLogin 死代码清理后收敛到本文件。
export type DeekSuckUser={id:string|number;username:string;role:string};
// Only public identity enters the renderer. Cookies and the site login stay in
// the same HttpOnly session used by model selection and Pocket.
export function createDeekSuckSession(enabled:boolean){
  type Service=Parameters<typeof Root>[0]["services"]["oauthService"];
  type User=Awaited<ReturnType<Service["restoreSession"]>>;
  let user:User=null,revision=0;
  const listeners=new Set<(state:"signed-in"|"signed-out")=>void>();
  const set=(next?:DeekSuckUser)=>{
    if((next?String(next.id):null)===(user?.id??null)&&next?.username===user?.username)return;
    user=next?{id:String(next.id),username:next.username,displayName:next.username}:null;
    revision++;
    for(const listener of listeners)listener(user?"signed-in":"signed-out");
  };
  const update=async()=>{
    if(!enabled)return null;
    const before=revision,session=await account("session");
    if(before===revision)set(session.authenticated?session.user:undefined);
    return user;
  };
  const projection=()=>({loginProvider:user?"DeekSuck":null,userId:user?.id??null,sessionRevision:user?String(revision):null,families:[]});
  const logout=async()=>{
    if(window.__NATSUM_POCKET__)throw Error("请在 DeekSuck 网站退出账号");
    await account("logout");set();window.dispatchEvent(new Event("natsum:account-logout"));
  };
  const interactive=async():Promise<never>=>{
    window.dispatchEvent(new Event("natsum:open-account"));
    throw Error("请在 DeekSuck 账号窗口登录");
  };
  const service:Service={
    onDidChangeSession:listener=>{listeners.add(listener);return {dispose:()=>{listeners.delete(listener);}};},
    getActiveProvider:async()=>projection().loginProvider,
    getProviders:async()=>enabled?[{id:"DeekSuck",displayName:"DeekSuck",enabled:true,order:0}]:[],
    getAccountAvailability:async()=>projection(),
    refreshAccountProfile:async()=>{await update();return projection();},
    restoreCachedSession:async()=>user,
    restoreCachedSessionState:async()=>user?{status:"authenticated",userInfo:user}:{status:"signed-out"},
    restoreSession:update,refreshToken:async()=>{await update();},
    logout,logoutAll:logout,
    startOAuth:interactive,startOAuthWithPolling:interactive,
    // Password login has no browser redirect or bearer-token handoff.
    getWebsiteSession:async()=>null,handleCallback:async()=>null,pollPendingOAuth:async()=>null,
    cancelPending:async()=>{window.dispatchEvent(new Event("natsum:close-account"));},
  };
  return {service,set,dispose:()=>listeners.clear()};
}
async function remoteState(params:object):Promise<RemoteState> {
  const state=await localValue<RemoteState>("remote",params);
  if(typeof state?.enabled!=="boolean"||typeof state.online!=="boolean"||typeof state.deviceName!=="string")throw Error("Deeksuck 远控返回了无效状态");
  return state;
}
function RemoteStatus({open,runtime,signedIn}:{open:boolean;runtime?:Runtime;signedIn:boolean}) {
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
      catch(reason){if(!disposed&&version===revision.current)setError(reason instanceof Error?reason.message:"Deeksuck 远控状态读取失败");}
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
    const model=selection?.provider==="DeekSuck"?selection.id:undefined;
    if(op==="enable"&&!model){setError("请先在模型菜单中选用 DeekSuck 模型。");return;}
    setBusy(true);setError("");
    const version=++revision.current;
    try{const next=await remoteState({op,...(op==="enable"?{provider:"DeekSuck",model}:{})});if(version===revision.current)setState(next);}
    catch(reason){setError(reason instanceof Error?reason.message:"Deeksuck 远控状态未更新");}
    finally{setBusy(false);}
  }
  const problem=error||(state?.failed||state?.direct&&!state.online?state.reason:"");
  const status=error?"未知":!state?"读取中…":state.online?"在线":state.direct||state.failed?"离线":state.enabled?"连接中":"已停用";
  return <section className="min-w-0 space-y-2" data-testid="natsum-remote-status">
    <div className="flex min-h-9 items-center gap-2 text-ui-base">
      <span>Pocket</span>
      <span className="min-w-0 flex-1 truncate text-ui-sm text-foreground-subtle" title={state?.deviceName}>
        {state?.deviceName??"本机"}
      </span>
      <span className="shrink-0 text-ui-sm text-foreground-subtle" role="status" title={state?.reason??undefined}
        data-testid="natsum-remote-online">{status}</span>
      {state?.direct?<a className="rounded-md p-1 hover:bg-hover focus-visible:ring-2" href="https://ai.iphone5.cn/natsum/"
          target="_blank" rel="noreferrer" title="打开 Pocket" aria-label="打开 Pocket">
          <ArrowUpRight className="size-4" aria-hidden="true"/>
        </a>:<Switch checked={Boolean(state?.enabled)} disabled={busy||!state||!signedIn}
          aria-label="Pocket 远控" title={state?.enabled?"停用远控":"启用远控"} data-testid="natsum-remote-toggle"
          onCheckedChange={enabled=>void change(enabled?"enable":"disable")}/>}
    </div>
    {problem&&<p className="break-words text-ui-sm text-destructive" role="alert">{problem}</p>}
  </section>;
}

async function account(action: string, payload: object = {}) {
  const response = await fetch(natsumPath("/natsum-files/v1/natsum/auth/" + action), {
    method: "POST", cache: "no-store", credentials: "same-origin", redirect: "error",
    headers: {"Content-Type": "application/json", "X-Natsum-Intent": "1"},
    body: JSON.stringify(payload), signal: AbortSignal.timeout(45000),
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body?.error?.message ?? "Deeksuck 连接失败");
  return body.value;
}

type LoginMode = "login" | "register" | "setup";

// 登录/注册/初始化表单：字段与校验语义沿用 deeksuck 站点原表单（用户名、密码、邀请码、确认密码），
// 视觉与交互层换成原生 Gloom 登录组件（见文件头注释）。
function DeeksuckLoginForm({onUser,initialize,onInitialize}:{
  onUser:(user:DeekSuckUser)=>void;
  initialize:boolean;
  onInitialize:(value:boolean)=>void;
}) {
  // initialize 表示本机账号服务尚未初始化：先走无邀请码的初始化表单，完成后落回登录。
  const [mode,setMode]=useState<LoginMode>(initialize ? "setup" : "login");
  const [username,setUsername]=useState("");
  const [password,setPassword]=useState("");
  const [confirmPassword,setConfirmPassword]=useState("");
  const [invitationCode,setInvitationCode]=useState("");
  const [showPassword,setShowPassword]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [busy,setBusy]=useState(false);
  const passwordInput=useRef<HTMLInputElement>(null);
  useEffect(()=>{
    // 会话接口晚于表单挂载返回 needsInitialization 时，补切到初始化模式。
    if(initialize)setMode(current=>current==="login" ? "setup" : current);
  },[initialize]);
  function switchMode(next:LoginMode) {
    setMode(next);setError("");setNotice("");
    setPassword("");setConfirmPassword("");setInvitationCode("");
  }
  async function submit(event:FormEvent) {
    event.preventDefault();
    if(busy)return;
    setError("");
    const name=username.trim();
    if(mode==="register"&&password!==confirmPassword){setError("两次输入的密码不一致");passwordInput.current?.focus();return;}
    setBusy(true);
    try {
      if(mode==="setup") {
        await account("setup",{username:name,password});
        onInitialize(false);
      } else if(mode==="register") {
        await account("register",{invitation_code:invitationCode.trim(),username:name,password});
      } else {
        const session=await account("login",{username:name,password});
        if(!session.authenticated||!session.user)throw new Error("登录未建立，请重试。");
        onUser(session.user);
        return;
      }
      // 初始化/注册成功后落回登录表单；保留已填用户名，密码清空重输。
      setMode("login");setPassword("");setConfirmPassword("");setInvitationCode("");
      setNotice(mode==="setup"?"初始化完成，请登录。":"注册成功，请登录。");
    } catch(failure) {
      setError(failure instanceof Error?failure.message:"Deeksuck 连接失败");
      passwordInput.current?.focus();
    } finally { setBusy(false); }
  }
  return <form className="space-y-4" onSubmit={event=>void submit(event)} data-testid="natsum-deeksuck-login">
    {mode==="register"&&<div className="space-y-1.5">
      <Label htmlFor="natsum-deeksuck-invitation">邀请码</Label>
      <Input id="natsum-deeksuck-invitation" size="lg" className="h-10" value={invitationCode} maxLength={80}
        autoComplete="off" spellCheck={false} disabled={busy}
        onChange={event=>setInvitationCode(event.target.value)}/>
    </div>}
    <div className="space-y-1.5">
      <Label htmlFor="natsum-deeksuck-username">用户名</Label>
      <Input id="natsum-deeksuck-username" size="lg" className="h-10" value={username} maxLength={mode==="setup"?12:20}
        placeholder={mode==="setup"?"最多 12 字":mode==="register"?"最多 20 字，不含空格":undefined} autoComplete="username" spellCheck={false} disabled={busy}
        onChange={event=>setUsername(event.target.value)}/>
    </div>
    <div className="space-y-1.5">
      <Label htmlFor="natsum-deeksuck-password">密码</Label>
      <div className="relative">
        <Input id="natsum-deeksuck-password" ref={passwordInput} type={showPassword?"text":"password"} size="lg"
          className="h-10 pr-10" value={password} minLength={mode==="login"?1:8} maxLength={128}
          placeholder={mode==="login"?undefined:"8–128 位"}
          autoComplete={mode==="login"?"current-password":"new-password"} disabled={busy}
          onChange={event=>setPassword(event.target.value)}/>
        <button type="button" className="absolute right-2.5 top-1/2 -translate-y-1/2 rounded-md p-0.5 text-foreground-subtle transition-colors hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          aria-label={showPassword?"隐藏密码":"显示密码"} aria-pressed={showPassword} title={showPassword?"隐藏密码":"显示密码"}
          onClick={()=>setShowPassword(value=>!value)}>
          {showPassword?<EyeOff className="size-4"/>:<Eye className="size-4"/>}
        </button>
      </div>
    </div>
    {mode==="register"&&<div className="space-y-1.5">
      <Label htmlFor="natsum-deeksuck-confirm">确认密码</Label>
      <Input id="natsum-deeksuck-confirm" type="password" size="lg" className="h-10" value={confirmPassword}
        minLength={8} maxLength={128} autoComplete="new-password" disabled={busy}
        onChange={event=>setConfirmPassword(event.target.value)}/>
    </div>}
    {error&&<Alert variant="destructive" data-testid="natsum-deeksuck-login-error">
      <TriangleAlertIcon className="size-4"/>
      <AlertDescription>{error}</AlertDescription>
    </Alert>}
    {notice&&<p className="text-ui-xs text-foreground-subtle" role="status">{notice}</p>}
    <Button type="submit" size="lg" className="h-10 w-full" disabled={busy} data-testid="natsum-deeksuck-login-submit">
      {busy?<LoaderCircle className="size-4 animate-spin"/>:null}
      {busy?"提交中…":mode==="setup"?"初始化本地账号":mode==="register"?"注册":"登录"}
    </Button>
    {mode!=="setup"&&<Button type="button" variant="ghost" size="lg" className="w-full text-foreground-subtle" disabled={busy}
      onClick={()=>switchMode(mode==="login"?"register":"login")}>
      {mode==="login"?"邀请码注册":"立即登录"}
    </Button>}
  </form>;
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
  // 登录信息属于整个工作区，不能等用户打开弹窗才同步。旧请求不得覆盖随后发生的登录。
  const epoch=useRef(0);
  const [checking,setChecking]=useState(true);
  useEffect(()=>{
    const current=++epoch.current;
    const refresh=async()=>{
      try{
        const data=await account("session");
        if(epoch.current!==current)return;
        setInitialize(data.needsInitialization===true);
        onUser(data.authenticated?data.user:undefined);
        setNotice("");
      }catch(error){
        if(epoch.current===current)setNotice(error instanceof Error?error.message:"账号服务不可用");
      }finally{if(epoch.current===current)setChecking(false);}
    };
    void refresh();
    return ()=>{epoch.current++;};
  },[open,onUser]);
  const logout=async()=>{
    epoch.current++;
    setBusy(true);setNotice("");
    try{await account("logout");await changeUser();onOpenChange(false);}
    catch(error){setNotice(error instanceof Error?error.message:"退出失败");}
    finally{setBusy(false);setChecking(false);}
  };
  return <Dialog open={open} onOpenChange={next => {setNotice(""); onOpenChange(next);}}>
    <DialogContent className="natsum-account max-h-[calc(100dvh-2rem)] overflow-y-auto">
      <DialogTitle className="min-w-0 truncate pr-6" title={user?.username}>{user?.username??"DeekSuck"}</DialogTitle>
      <DialogDescription className="sr-only">管理 DeekSuck 账号和 Pocket 连接</DialogDescription>
      {checking&&!user?<LoaderCircle className="mx-auto size-4 animate-spin" aria-label="读取账号"/>:
        !user&&!window.__NATSUM_POCKET__&&<DeeksuckLoginForm onUser={next=>{epoch.current++;setChecking(false);void changeUser(next);}} initialize={initialize} onInitialize={setInitialize}/>}
      {open&&user&&window.__NATSUM_POCKET__!==true&&<RemoteStatus open runtime={runtime} signedIn/>}
      {open&&notice&&<p className="text-ui-xs text-foreground-subtle" role="status">{notice}</p>}
      {window.__NATSUM_POCKET__&&<a className="text-ui-sm underline" href="/">管理 DeekSuck 账号</a>}
      {user&&!window.__NATSUM_POCKET__&&<Button variant="outline" size="lg" className="h-10 w-full" disabled={busy} data-testid="natsum-account-logout"
        onClick={()=>void logout()}>
        {busy?<LoaderCircle className="size-4 animate-spin"/>:null}
        退出登录
      </Button>}
    </DialogContent>
  </Dialog>;
}