// The original Dumps terminal controller uses a caller-chosen tab id. Only
// this host knows the corresponding Natsum PTY handle. No global PTY listing.
import type { Runtime } from "./natsum-offline.js";
import {natsumPath,natsumCredentials} from "./natsum-chat.js";
import {workspaceHeaders} from "./natsum-workspace.js";

const shell = { path: "/bin/bash", args: ["--noprofile", "--norc", "-ri"], name: "Bash · 只读工作区" };
const limits = { maxInputBytes: 4096, maxBufferedBytes: 32768, maxCols: 1000, maxRows: 500, scrollback: 1000 };
const ok = (value?: unknown) => ({ ok: true, value });
const fail = (message: string, code = "terminal/unavailable", details: object = {}) =>
  ({ ok: false, error: { code, message, details } });
interface Info {
  id: string;
  title: string;
  cwd: string;
  cols: number;
  rows: number;
  shell: typeof shell;
  origin: "user";
  control: "user";
  state: "running" | "exited";
  exitCode: null;
}
interface Seat {
  handle: string;
  info: Info;
  screen: string;
  pending: string;
  attachment?: string;
  sequence: number;
  lastRead: number;
}
interface Owner {
  sessionId: string;
  tabs: Map<string, Seat>;
  closed: Set<string>;
  pending: Promise<void>;
  disposed: boolean;
  stop: () => void;
}
const owners = new WeakMap<Runtime, Owner>();
const validId = (value: unknown): value is string => typeof value === "string" && /^[\w-]{1,128}$/u.test(value);
const size = (v: unknown, max: number): v is number => typeof v === "number" && Number.isInteger(v) && v > 0 && v <= max;
const fields = (value: unknown) => value && typeof value === "object" ? value as Record<string, unknown> : {};

async function pty(params: object): Promise<{id: string; data: string; exited: boolean}> {
  const response = await fetch(natsumPath("/natsum-files/v1/natsum/terminal"), {
    method: "POST", credentials: natsumCredentials(), redirect: "error", cache: "no-store", signal: AbortSignal.timeout(5000),
    headers: { "Content-Type": "application/json", ...workspaceHeaders(), "X-Natsum-Intent": "1" }, body: JSON.stringify(params),
  });
  const result = await response.json();
  if (!response.ok) {
    if (response.status === 404 && "id" in params && typeof params.id === "string")
      return {id: params.id, data: "", exited: true};
    throw new Error(result?.error?.message ?? "本机只读终端不可用");
  }
  const reply = result?.value;
  if (!reply || typeof reply.id !== "string" || !reply.id || typeof reply.data !== "string" ||
      typeof reply.exited !== "boolean" || ("id" in params && reply.id !== params.id))
    throw new Error("终端服务返回了无效响应");
  return reply;
}

// The PTY drains on every request. Serialize reads, resizes and writes and keep
// a bounded ANSI replay for xterm's reset-and-write snapshot on reattachment.
function append(text: string, data: string) {
  const next = text + data;
  const from = next.length - 1024 * 1024;
  if (from <= 0) return next;
  const newline = next.indexOf("\n", from);
  return next.slice(newline >= from && newline < from + 8192 ? newline + 1 : from);
}
async function update(seat: Seat, params: object) {
  const reply = await pty({ ...params, id: seat.handle });
  seat.lastRead = Date.now();
  if (reply.data) {
    seat.screen = append(seat.screen, reply.data);
    seat.pending = append(seat.pending, reply.data);
  }
  if (reply.exited) seat.info = { ...seat.info, state: "exited" };
}

/** Unmount and session changes release only PTYs allocated by this workbench. */
export function disposeTerminals(runtime: Runtime) {
  const owner = owners.get(runtime);
  if (!owner) return;
  owners.delete(runtime);
  owner.disposed = true;
  owner.stop();
  // Include a start that was already in flight when the view was unmounted.
  void owner.pending.then(async () => {
    const running = [...owner.tabs.values()].filter(seat => seat.info.state === "running");
    owner.tabs.clear();
    await Promise.allSettled(running.map(seat => pty({ op: "close", id: seat.handle })));
  });
}

function ownerFor(runtime: Runtime, sessionId: string) {
  const prev = owners.get(runtime);
  if (prev?.sessionId === sessionId) return prev;
  disposeTerminals(runtime);
  const owner: Owner = { sessionId, tabs: new Map(), closed: new Set(), pending: Promise.resolve(),
    disposed: false, stop: runtime.chat.subscribe(() => {
      if (runtime.getView().sessionId !== sessionId) disposeTerminals(runtime);
    }) };
  owners.set(runtime, owner);
  return owner;
}

async function execute(runtime: Runtime, owner: Owner, action: string, args: unknown[]) {
  if (owner.disposed || runtime.getView().sessionId !== owner.sessionId) return fail("终端所属会话已切换");
  if (action === "terminal/list") return ok([...owner.tabs.values()].map(seat => seat.info));
  if (!runtime.info.terminalEnabled && action !== "terminal/close") return fail("本机只读终端未启用");
  if (action === "terminal/environment") return ok({ ...limits, cwd: runtime.info.root });
  if (action === "terminal/shells") return ok([shell]);
  const create = fields(args[1]);
  const id = action === "terminal/create" ? create.id : args[1];
  if (!validId(id)) return fail("终端标识无效");
  const seat = owner.tabs.get(id);
  if (action === "terminal/create") {
    if (owner.closed.has(id)) return fail("这个终端已经关闭");
    if (seat) return ok(seat.info);
    if (owner.tabs.size >= 4) return fail("最多同时保留 4 个终端", "terminal/limit-reached", {limit: 4});
    const {cols, rows, shellPath} = create;
    if (shellPath !== undefined && shellPath !== shell.path) return fail("仅支持工作区只读 Bash");
    if (!size(cols, limits.maxCols) || !size(rows, limits.maxRows)) return fail("终端尺寸无效");
    const reply = await pty({op: "start", cols, rows});
    const info: Info = {id, title: shell.name, cwd: runtime.info.root, shell, cols, rows, origin: "user", control: "user",
      state: reply.exited ? "exited" : "running", exitCode: null};
    owner.tabs.set(id, {handle: reply.id, info, screen: reply.data, pending: "", sequence: 0, lastRead: Date.now()});
    return ok(info);
  }
  if (action === "terminal/close") {
    if (seat?.info.state === "running") await pty({op: "close", id: seat.handle});
    owner.tabs.delete(id);
    owner.closed.add(id);
    return ok();
  }
  if (!seat) return fail("该终端不属于当前工作台，或已关闭");
  switch (action) {
    case "terminal/rename": {
      const title = typeof args[2] === "string" ? args[2].trim() : "";
      if (!title || title.length > 120 || Array.from(title).some(c=>c.charCodeAt(0)<32 || c.charCodeAt(0)===127)) return fail("终端标题无效");
      seat.info = {...seat.info, title};
      return ok();
    }
    case "terminal/retain":
      if (seat.info.state === "running" && Date.now() - seat.lastRead >= 15000) await update(seat, {op: "poll"});
      return ok(seat.info);
    case "terminal/attach":
      if (!validId(args[2])) return fail("终端连接标识无效");
      seat.attachment = args[2];
      seat.sequence = 0;
      seat.pending = "";
      return ok({type: "snapshot", sequence: 0, screen: seat.screen, info: seat.info, writable: seat.info.state === "running"});
    case "terminal/stream": {
      if (!seat.attachment || args[2] !== seat.attachment) return fail("当前终端连接已失效");
      const command = fields(args[3]);
      const input = args[3] !== undefined;
      if (input && command.sequence !== seat.sequence + 1) return fail("终端输入序号无效，未自动重试");
      const refused = seat.info.state !== "running";
      if (!refused) {
        if (!input) await update(seat, {op: "poll"});
        else if (command.type === "resize" && size(command.cols, limits.maxCols) && size(command.rows, limits.maxRows)) {
          const {cols, rows} = command;
          await update(seat, {op: "resize", cols, rows});
          seat.info = {...seat.info, cols, rows};
        } else if (command.type === "write" && typeof command.data === "string" &&
                   new TextEncoder().encode(command.data).length <= limits.maxInputBytes) {
          await update(seat, {op: "input", data: command.data});
        } else return fail("无效的终端输入或尺寸，每次输入限 4 KiB");
      }
      if (input) seat.sequence++;
      const data = seat.pending;
      seat.pending = "";
      return ok({data, info: seat.info, refused});
    }
    default: return fail("未知的终端操作");
  }
}

export function terminalRequest(runtime: Runtime, action: string, args: unknown[]) {
  const sessionId = runtime.getView().sessionId;
  if (args[0] !== sessionId) return Promise.resolve(fail("只允许操作当前会话的终端"));
  const owner = ownerFor(runtime, sessionId);
  const result = owner.pending.then(() => execute(runtime, owner, action, args))
    .catch((error: unknown) => fail(error instanceof Error ? error.message : "终端服务不可用"));
  owner.pending = result.then(() => {});
  return result;
}
