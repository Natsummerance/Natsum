// Deeksuck 账号入口对话框。
// 登录/注册表单复用原生 Gloom 登录布局与交互（对照 references/gloom packages/ui/src/login/LoginApiKeyForm.tsx
// 与 WelcomeScreen.tsx LoginPanel）：Label+Input 字段组、destructive Alert 报错、
// 等待态全宽主按钮内嵌 LoaderCircle、outline 按钮切换登录/注册模式、底部文字提示。
// 对话框外壳、Pocket 远控状态卡与同源传输保持原有实现，只重写表单层。
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Eye, EyeOff, LoaderCircle, TriangleAlertIcon } from "lucide-react";
import { Alert, AlertDescription } from "../../ui/src/components/ui/alert.js";
import { Button } from "../../ui/src/components/ui/button.js";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../ui/src/components/ui/dialog.js";
import { Input } from "../../ui/src/components/ui/input.js";
import { Label } from "../../ui/src/components/ui/label.js";
import { SettingsGroupCard, SettingsRow } from "../../ui/src/settings/SettingsPageParts.js";
import { localValue, natsumPath } from "./natsum-chat.js";
import type { Runtime } from "./natsum-offline.js";

type RemoteState={enabled:boolean;online:boolean;owner?:{id:number;username:string};deviceName:string;deviceId?:string;reason?:string|null};

// Deeksuck 用户投影：与后端 deeksuck_auth.public_user 契约一致（id/username/role）。
// 原类型声明在 deeksuck/login.d.ts；该文件随 mountLogin 死代码清理后收敛到本文件。
export type DeekSuckUser={id:string|number;username:string;role:string};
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
    // 启用时优先使用当前选中的 Deeksuck 模型；没有则取目录中第一个 Deeksuck 模型。
    // 远控绑定只要求账号，模型仅作为目录校验参数，不再强制用户先切换模型。
    const model=selection?.provider==="DeekSuck"?selection.id:(runtime?.catalog??[]).find(item=>item.provider==="DeekSuck")?.id;
    if(op==="enable"&&!model){setError("暂无可用的 Deeksuck 模型。请在模型设置中刷新目录后重试。");return;}
    setBusy(true);setError("");
    const version=++revision.current;
    try{const next=await remoteState({op,...(op==="enable"?{provider:"DeekSuck",model}:{})});if(version===revision.current)setState(next);}
    catch(reason){setError(reason instanceof Error?reason.message:"Deeksuck 远控状态未更新");}
    finally{setBusy(false);}
  }
  // 远控已在线且绑定账号时，三行状态只是「一切正常」的复读；收起状态卡，只留停用入口。
  const fullyConnected = signedIn && state?.online === true && !!state.owner;
  return <section className="space-y-2" data-testid="natsum-remote-status">
    <h3 className="text-ui-base font-medium">同账号 Deeksuck 远控</h3>
    {!fullyConnected && <SettingsGroupCard>
      <SettingsRow label="连接状态" control={<span data-testid="natsum-remote-online">{!signedIn?"未登录":error?"状态未知":state ? state.online?"在线":state.enabled?"连接中":"未连接" : "正在读取…"}</span>}/>
      <SettingsRow label="所属账号" control={<span className="break-all">{signedIn?state?.owner?.username??"尚未绑定":"未登录"}</span>}/>
      <SettingsRow label="设备名称" control={<span className="break-all">{state?.deviceName??"—"}</span>}/>
    </SettingsGroupCard>}
    {signedIn&&state?.reason&&<p className="text-ui-sm text-foreground-subtle" role="status">{state.reason}</p>}
    {error&&<p className="text-ui-sm text-destructive" role="alert">{error}</p>}
    <div className="flex justify-end"><Button variant="outline" size="sm" disabled={busy||!state||!signedIn} data-testid="natsum-remote-toggle" onClick={()=>void change(state?.enabled?"disable":"enable")}>
      {state?.enabled?"停用远控":"启用远控"}
    </Button></div>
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
        placeholder="请输入管理员发放的邀请码" autoComplete="off" spellCheck={false} disabled={busy}
        onChange={event=>setInvitationCode(event.target.value)}/>
      <p className="text-ui-xs text-foreground-subtle">管理员生成，默认 7 天有效；成功注册后立即失效。</p>
    </div>}
    <div className="space-y-1.5">
      <Label htmlFor="natsum-deeksuck-username">用户名</Label>
      <Input id="natsum-deeksuck-username" size="lg" className="h-10" value={username} maxLength={20}
        placeholder="请输入用户名" autoComplete="username" spellCheck={false} disabled={busy}
        onChange={event=>setUsername(event.target.value)}/>
      <p className="text-ui-xs text-foreground-subtle">
        {mode==="setup" ? "本地管理员，最多 12 字" : mode==="register" ? "最多 20 字，不含空白字符" : "使用管理员创建或邀请注册的用户名"}
      </p>
    </div>
    <div className="space-y-1.5">
      <Label htmlFor="natsum-deeksuck-password">密码</Label>
      <div className="relative">
        <Input id="natsum-deeksuck-password" ref={passwordInput} type={showPassword?"text":"password"} size="lg"
          className="h-10 pr-10" value={password} minLength={mode==="login"?1:8} maxLength={128}
          placeholder={mode==="login"?"请输入密码":"设置 8–128 位密码"}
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
        minLength={8} maxLength={128} placeholder="请再次输入密码" autoComplete="new-password" disabled={busy}
        onChange={event=>setConfirmPassword(event.target.value)}/>
    </div>}
    {error&&<Alert variant="destructive" data-testid="natsum-deeksuck-login-error">
      <TriangleAlertIcon className="size-4"/>
      <AlertDescription>{error}</AlertDescription>
    </Alert>}
    {notice&&<p className="text-ui-xs text-foreground-subtle" role="status">{notice}</p>}
    <Button type="submit" size="lg" className="h-10 w-full" disabled={busy} data-testid="natsum-deeksuck-login-submit">
      {busy?<LoaderCircle className="size-4 animate-spin"/>:null}
      {busy?"正在提交…":mode==="setup"?"初始化本地账号":mode==="register"?"注册":"登录"}
    </Button>
    {mode!=="setup"&&<Button type="button" variant="outline" size="lg" className="h-10 w-full" disabled={busy}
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
      <DialogTitle>Deeksuck 账号</DialogTitle>
      <DialogDescription>{user ? user.username + " · 退出也会结束关联的 Deeksuck 网站会话。" : "本地工作区可直接使用。登录后自动绑定同账号 Deeksuck 远控，并可选择 Deeksuck 模型、查询余额、套餐和用量。"}</DialogDescription>
      {!user&&<DeeksuckLoginForm onUser={changeUser} initialize={initialize} onInitialize={setInitialize}/>}
      {!user&&<Button variant="outline" size="lg" className="h-10 w-full" disabled={busy} data-testid="natsum-account-session"
        onClick={()=>void run("session")}>
        {busy?<LoaderCircle className="size-4 animate-spin"/>:null}
        关联 Deeksuck 已登录的账号
      </Button>}
      {open&&<RemoteStatus open={open} runtime={runtime} signedIn={!!user}/>}
      {open&&notice&&<p className="text-ui-xs text-foreground-subtle" role="status">{notice}</p>}
      {user&&<Button variant="outline" size="lg" className="h-10 w-full" disabled={busy} data-testid="natsum-account-logout"
        onClick={()=>void run("logout")}>
        {busy?<LoaderCircle className="size-4 animate-spin"/>:null}
        退出 Deeksuck
      </Button>}
    </DialogContent>
  </Dialog>;
}