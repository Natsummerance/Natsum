export type PlanReceipt = (result: "sent" | "blocked") => void;
type GoalRef = { id: string; revision: number };
type ModeState = {
  connected: boolean; locked: boolean; running?: boolean; sessionId: string; revision: number;
  permissionPending?: boolean;
  preset?: "standard"|"ptc"|"minimal"|"cordis"; teamEnabled?: boolean; teamAvailable?: boolean;
  presetLocked?:boolean; presetLockValue?:"standard"|"ptc"|"minimal"|"cordis";
  plan?: { active: boolean; pending: boolean };
  planExecutor?: string;
  goal?: (GoalRef & { objective: string; phase: "active" | "paused" | "blocked" | "complete"; maxGoalRounds: number }) | null;
  permissions?: { currentValue: string; effectiveValue?: string };
  permissionCatalog?: {
    options: {value:string; name:string; description?:string}[];
    defaultOptions: {value:string; name:string}[];
    defaultPreset: string;
  };
  error?: string;
};
// Keep old switch commands unchanged. A task must start on the first line and
// occupy that line alone. Text inside pasted code or a quoted prompt is literal.
export function parsePlanCommand(text: string) {
  const toggle = /^\/plan(?:\s+(on|off))?$/i.exec(text.trim());
  if (toggle) return { active: toggle[1] ? toggle[1].toLowerCase() === "on" : undefined, prompt: undefined };
  const task = /^\/plan[ \t]+([^\r\n]+)$/i.exec(text);
  if (task?.[1]?.trim()) return { active: true, prompt: task[1] };
}

type ModePolicy = {
  executor: () => string;
  supports: (executor:string, preset:string, feature:string) => boolean;
};

export function createModes(call: <T>(action: string, params: object) => Promise<T>,
    changed: (sessionId: string, planExecutor?: string) => void, policy?: ModePolicy) {
  const listeners = new Set<() => void>();
  let state: ModeState = { connected: false, locked: true, sessionId: "", revision: 0 };
  let running = false;
  let generation = 0;
  function publish(next: ModeState) {
    state = next;
    for (const fn of listeners) fn();
    changed(state.sessionId,planSelection());
  }
  function canPlan(executor=policy?.executor(),preset:string=state.preset??"standard") {
    return !policy||Boolean(executor&&policy.supports(executor,preset,"planMode"));
  }
  function planSelection() {
    // 上一轮可能使用 Pi。恢复或收到对端计划时使用宿主确认的选择，旧计划缺少记录时
    // 才按能力恢复自动路由。运行中的内核与权限继续由当前回合回执决定。
    if (!state.connected || state.locked || !state.plan?.active) return;
    if (state.planExecutor && canPlan(state.planExecutor)) return state.planExecutor;
    if (!canPlan() && canPlan("auto")) return "auto";
  }
  function selectPlanExecutor(sessionId:string, executor:string) {
    return canPlan(executor)
      ? change("selectPlanExecutor",{executor},sessionId)
      : exitPlanReadOnly(sessionId);
  }
  async function exitPlanReadOnly(sessionId:string): Promise<string|null> {
    if(!state.plan?.active)return null;
    const error=await change("exitPlanReadOnly",{},sessionId);
    const next=adapter.getSnapshot();
    return error??(next.sessionId===sessionId&&next.plan?.active===false&&next.permissions?.currentValue==="read-only"
      ? null : "未确认只读权限，请重新选择");
  }
  let pendingPermission: Promise<string|null>|undefined;
  function change(op: string, args: object = {}, sessionId = state.sessionId):Promise<string|null> {
    if(op!=="permission"||state.locked||!state.connected||sessionId!==state.sessionId||state.plan?.active){
      return apply(op,args,sessionId);
    }
    const result=apply(op,args,sessionId);
    pendingPermission=result;
    return result.finally(()=>{if(pendingPermission===result)pendingPermission=undefined;});
  }
  async function apply(op:string,args:object,sessionId:string):Promise<string|null> {
    // 运行时允许原生目标暂停，权限和内核等配置仍保持锁定。
    if (op !== "get" && ((state.locked && !(running && op === "pause")) || !state.connected || sessionId !== state.sessionId)) return "请稍后重试";
    const enabling=op==="plan"&&"active" in args&&args.active===true;
    if(enabling&&!canPlan())return "此内核或预设不支持计划模式";
    if(op==="permission"&&state.plan?.active)return "计划模式下仅可查看，请先退出计划模式";
    if(op==="permission"&&policy&&(!("value" in args)||typeof args.value!=="string"
      ||!state.permissionCatalog?.options.some(option=>option.value===args.value)
      ||!policy.supports(policy.executor(),state.preset??"standard",args.value)))return "此内核或预设不支持所选权限";
    if(op==="preset"&&"value" in args&&typeof args.value==="string"&&state.plan?.active&&!canPlan(policy?.executor(),args.value)){
      if(state.presetLocked)return "当前预设已锁定";
      const from=policy?.executor();
      const error=await exitPlanReadOnly(sessionId);
      if(error)return error;
      if(sessionId!==state.sessionId||state.locked||policy?.executor()!==from)return "会话或内核已切换";
    }
    const version = ++generation;
    const versioned = op === "plan" || op === "exitPlanReadOnly" || op === "permission" || op === "selectPlanExecutor";
    publish(op === "get" && sessionId !== state.sessionId ? { sessionId, locked: true, connected: false, revision: 0 } : { ...state, locked: true, permissionPending: op==="permission" });
    try {
      const expected = versioned ? {
        expectedRevision: state.revision,
        ...((enabling||op==="permission")&&policy?{executor:policy.executor()}:{})
      } : {};
      const next = await call<ModeState>("modes", { op, sessionId, ...args, ...expected });
      if (version !== generation || next.sessionId !== sessionId) return "会话已切换";
      publish({ ...next, locked: running, running });
      if(op==="permission"&&(!("value" in args)||next.permissions?.currentValue!==args.value)){
        return "权限已变化，请确认后再发送";
      }
      return null;
    } catch (reason) {
      const error = reason instanceof Error ? reason.message : "模式服务不可用";
      if (version === generation) {
        publish({ ...state, locked: running, permissionPending:false, error });
        if (versioned) await refresh(sessionId).catch(() => {});
      }
      return error;
    }
  }
  async function plan(value: boolean | undefined, sessionId: string, supported: boolean) {
    if (!supported) return "此内核或预设不支持计划模式";
    const active = value ?? !state.plan?.active;
    const error = await change("plan", {active}, sessionId);
    return error ?? (state.sessionId === sessionId && state.plan?.active === active ? null : "计划状态已更新，请重新确认");
  }
  async function refresh(sessionId:string){
    if(!state.connected||state.sessionId!==sessionId||(state.locked&&!running))return;
    const version=generation;
    const next=await call<ModeState>("modes",{op:"get",sessionId});
    if(version===generation && state.sessionId===sessionId && next.sessionId===sessionId && next.revision>state.revision){
      publish({...next,locked:running,running});
    }
  }
  const adapter = {
    getSnapshot: () => state,
    subscribe(fn: () => void) { listeners.add(fn); return () => { listeners.delete(fn); }; },
    exitPlan: (id: string) => change("plan", {active: false}, id),
    selectTeamMode: (id:string, enabled:boolean) => change("team",{enabled},id),
    selectPermission: async (id: string, value: string) => !(await change("permission", {value}, id)),
    async mutateGoal(id: string, ref: GoalRef, action: "edit" | "pause" | "resume" | "clear", objective?: string) {
      const error = await change(action, { ref, ...(action === "edit" ? { objective } : {}) }, id);
      return error ? { ok: false as const, error: { code: "mutation_failed", message: error } } : { ok: true as const, value: state.goal };
    },
  };
  return { adapter, change, plan, canPlan, selectPlanExecutor, exitPlanReadOnly, refresh,
    // 普通排队同样绑定授权版本。上传附件后若其他窗口改权，服务端会拒绝旧草稿。
    queuedMode:()=>({expectedModeRevision:state.revision,...(canPlan()&&state.plan?.active?{planEnabled:true}:{})}),
    refreshAfter:(turn:{executor?:string;planActive?:boolean;modeRevision?:number})=>
      turn.executor==="dsh"||turn.planActive===true||state.plan?.active===true||(turn.modeRevision??0)>state.revision,
    permissionWrite: (id:string)=>state.sessionId===id&&state.permissionPending?pendingPermission:undefined,
    bind: (id: string) => change("get", {}, id),
    lock(value: boolean) { running = value; publish({ ...state, locked: running, running }); },
    dispose() { generation++; listeners.clear(); },
  };
}
