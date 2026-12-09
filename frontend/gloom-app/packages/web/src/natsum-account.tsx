import { useEffect, useRef, useState } from "react";
import { mountLogin, type DeekSuckUser } from "./deeksuck/login.js";
import { Dialog, DialogContent, DialogDescription, DialogTitle } from "../../ui/src/components/ui/dialog.js";
import { Button } from "../../ui/src/components/ui/button.js";

async function account(action: string, payload = {}) {
  const response = await fetch("/natsum-files/v1/natsum/auth/" + action, {
    method: "POST", cache: "no-store", credentials: "same-origin", redirect: "error",
    headers: {"Content-Type": "application/json", "X-Natsum-Intent": "1"},
    body: JSON.stringify(payload), signal: AbortSignal.timeout(15000),
  });
  const body = await response.json();
  if (!response.ok) throw new Error(body?.error?.message ?? "DeekSuck 连接失败");
  return body.value;
}
function LoginForm({onUser}: {onUser: (user: DeekSuckUser) => void}) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const node = host.current!;
    mountLogin(node, (path, init) => account(path.slice("/api/".length), init.body), onUser);
    return () => node.replaceChildren();
  }, [onUser]);
  return <div ref={host}/>;
}

export function AccountDialog({ open, onOpenChange, user, onUser }: {
  open: boolean; onOpenChange: (open: boolean) => void; user?: DeekSuckUser; onUser: (user?: DeekSuckUser) => void;
}) {
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  async function run(action: "session" | "logout") {
    setBusy(true);
    setNotice("");
    try {
      const data = await account(action);
      onUser(data.user);
      if (action === "session" && !data.authenticated) setNotice("未找到可关联的本站会话，请登录。");
    } catch (error) { setNotice(error instanceof Error ? error.message : "账号服务不可用"); }
    finally { setBusy(false); }
  }
  return <Dialog open={open} onOpenChange={next => {setNotice(""); onOpenChange(next);}}>
    <DialogContent className="natsum-account">
      <DialogTitle>DeekSuck 账号</DialogTitle>
      <DialogDescription>{user ? user.username + " · 退出也会结束关联的 DeekSuck 网站会话。" : "本地工作区可直接使用。登录仅关联网站身份，不上传本机对话。"}</DialogDescription>
      {!user && <LoginForm onUser={onUser}/>}
      {notice && <p role="status">{notice}</p>}
      <Button variant="outline" disabled={busy} onClick={() => void run(user ? "logout" : "session")}>
        {user ? "退出 DeekSuck" : "关联本机已登录的账号"}
      </Button>
    </DialogContent>
  </Dialog>;
}
