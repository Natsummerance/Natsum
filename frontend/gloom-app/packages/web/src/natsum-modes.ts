type GoalRef = { id: string; revision: number };
type ModeState = {
  connected: boolean; locked: boolean; running?: boolean; sessionId: string; revision: number;
  preset?: "standard"|"ptc"|"minimal"|"cordis"; teamEnabled?: boolean; teamAvailable?: boolean;
  presetLocked?:boolean; presetLockValue?:"standard"|"ptc"|"minimal"|"cordis";
  plan?: { active: boolean; pending: boolean };
  goal?: (GoalRef & { objective: string; phase: "active" | "paused" | "blocked" | "complete"; maxGoalRounds: number }) | null;
  permissions?: { currentValue: string };
  error?: string;
};
export function createModes(call: <T>(action: string, params: object) => Promise<T>, changed: () => void) {
  const listeners = new Set<() => void>();
  let state: ModeState = { connected: false, locked: true, sessionId: "", revision: 0 };
  let running = false;
  let generation = 0;
  function publish(next: ModeState) {
    state = next;
    for (const fn of listeners) fn();
    changed();
  }
  async function change(op: string, args: object = {}, sessionId = state.sessionId) {
    if (op !== "get" && (state.locked || !state.connected || sessionId !== state.sessionId)) return "请稍后重试";
    const version = ++generation;
    publish(op === "get" ? { sessionId, locked: true, connected: false, revision: 0 } : { ...state, locked: true });
    try {
      const next = await call<ModeState>("modes", { op, sessionId, ...args });
      if (version !== generation || next.sessionId !== sessionId) return "会话已切换";
      publish({ ...next, locked: running });
      return null;
    } catch (reason) {
      const error = reason instanceof Error ? reason.message : "模式服务不可用";
      if (version === generation) publish({ ...state, locked: running, error });
      return error;
    }
  }
  const adapter = {
    getSnapshot: () => state,
    subscribe(fn: () => void) { listeners.add(fn); return () => listeners.delete(fn); },
    exitPlan: (id: string) => change("plan", {active: false}, id),
    selectTeamMode: (id:string, enabled:boolean) => change("team",{enabled},id),
    selectPermission: async (id: string, value: string) => !(await change("permission", {value}, id)),
    async mutateGoal(id: string, ref: GoalRef, action: "edit" | "pause" | "resume" | "clear", objective?: string) {
      const error = await change(action, { ref, ...(action === "edit" ? { objective } : {}) }, id);
      return error ? { ok: false as const, error: { code: "mutation_failed", message: error } } : { ok: true as const, value: state.goal };
    },
  };
  return { adapter, change, bind: (id: string) => change("get", {}, id),
    lock(value: boolean) { running = value; publish({ ...state, locked: running, running }); },
    dispose() { generation++; listeners.clear(); },
  };
}
