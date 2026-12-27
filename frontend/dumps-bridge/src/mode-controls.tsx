import { Menu, MenuItemButton } from '../../references/dumps/packages/client/ui-primitives/src/client/Menu.tsx'
import presetCss from '../../references/dumps/packages/client/ui-agent-preset/src/client/AgentPresetSeat.module.css'
import { Context } from '@dumps/cordis'
import { createContext, useContext, useEffect, useMemo, useRef, useState, useSyncExternalStore, type ComponentProps, type ReactNode } from 'react'
import { SlotRegistry } from '../../references/dumps/packages/client/ui-renderer/src/client/registry.ts'
import { createSlotRenderer } from '../../references/dumps/packages/client/ui-renderer/src/client/scoped-slots.tsx'
import { installIconSprite } from '../../references/dumps/packages/client/ui-theme/src/client/icon-sprite.ts'
import { PlanChip } from '../../references/dumps/packages/client/ui-plan/src/client/PlanModeControl.tsx'
import { TeamModePane } from '../../references/dumps/packages/client/ui-agent-team/src/client/TeamModeToggle.tsx'
import { TeamDisableConfirmation } from '../../references/dumps/packages/client/ui-agent-team/src/client/TeamDisableConfirmation.tsx'
import { zh as teamZh } from '../../references/dumps/packages/client/ui-agent-team/src/client/locales.ts'
import { zh as planZh } from '../../references/dumps/packages/client/ui-plan/src/client/locales.ts'
import { GoalBar } from '../../references/dumps/packages/client/ui-goal/src/client/GoalBar.tsx'
import { zh as goalZh } from '../../references/dumps/packages/client/ui-goal/src/client/locales.ts'
import { PermissionSelect } from '../../references/dumps/packages/client/ui-permission-presets/src/client/PermissionSelect.tsx'
import { accessEn, accessZh } from '../../references/dumps/packages/client/ui-permission-presets/src/client/locales.ts'

type GoalRef = { id: string; revision: number }
type Goal = GoalRef & { objective: string; phase: 'active' | 'paused' | 'blocked' | 'complete'; maxGoalRounds: number; blockedReason?: { code: string; message: string } }
type PermissionCatalog = { options: { value: string; name: string; description?: string }[]; defaultOptions: { value: string; name: string }[]; defaultPreset: string }

/** Facts received from the current session. Unknown capabilities must stay absent. */
export interface ModeSnapshot {
  connected: boolean
  sessionId?: string
  locked?: boolean
  /** Omit when the host has not supplied actual running state. */
  running?: boolean
  teamEnabled?: boolean
  teamAvailable?: boolean
  plan?: { active: boolean; pending: boolean }
  goal?: Goal | null
  /** Live process activation is valid only for its matching goal revision. */
  goalActivation?: GoalRef & { activation: 'armed' | 'disarmed' }
  permissions?: { currentValue: string }
  permissionCatalog?: PermissionCatalog | null
}

type GoalResult = { ok: true; value?: unknown } | { ok: false; error: { code: string; message: string } }

/** Real session adapter; implementations must enforce their own permissions and CAS. */
export interface DumpsModeAdapter {
  getSnapshot(): ModeSnapshot
  subscribe(listener: () => void): () => void
  exitPlan?(sessionId: string): Promise<string | null>
  selectTeamMode?(sessionId:string, enabled:boolean):Promise<string | null>
  selectPermission?(sessionId: string, value: string): Promise<boolean>
  mutateGoal?(sessionId: string, ref: GoalRef, action: 'edit' | 'pause' | 'resume' | 'clear', objective?: string): Promise<GoalResult>
}

const disconnected: ModeSnapshot = Object.freeze({ connected: false })
const offline = { getSnapshot: () => disconnected, subscribe: () => () => {} }
export const ModeAdapterContext = createContext<DumpsModeAdapter | undefined>(undefined)

function useSource(adapter: DumpsModeAdapter | undefined) {
  return useMemo(() => adapter === undefined ? offline : {
    getSnapshot: () => adapter.getSnapshot(),
    subscribe: (listener: () => void) => adapter.subscribe(listener),
  }, [adapter])
}

function useMode() {
  const adapter = useContext(ModeAdapterContext)
  const source = useSource(adapter)
  const snapshot = useSyncExternalStore(source.subscribe, source.getSnapshot, source.getSnapshot)
  return { adapter, snapshot }
}

const unavailable = { ok: false as const, error: { code: 'unavailable', message: '当前会话服务不可用' } }

/** Bind the original model-menu pane and its session-targeted confirmation to a local root conversation. */
export function TeamSeat({lastModel}: {lastModel?:string}) {
  const {adapter,snapshot} = useMode()
  const [confirm,setConfirm] = useState<string>()
  const [error,setError] = useState('')
  const id=snapshot.sessionId
  if (!id || !snapshot.connected || snapshot.teamAvailable===false || typeof snapshot.teamEnabled!=='boolean' || !adapter?.selectTeamMode) return null
  const t=(key:string,params?:{message?:string}) => ((teamZh as Record<string,string>)[key]||key).replace('{message}',params?.message || '')
  const value = {agentTeam:{enabled:snapshot.teamEnabled},modelSelection:{lastUsed:lastModel?{model:lastModel}:null}}
  return <>
    <TeamModePane {...{
      sessionId:id, locked:!!snapshot.locked,
      useSession:(select:(value:object)=>unknown)=>select({subagent:null}),
      useSessions:(select:(value:object)=>unknown)=>select({byId:{[id]:{origin:'root'}}}),
      useProjection:(key:keyof typeof value)=>value[key], t, reportFailure:setError,
      selectTeamMode:(enabled:boolean)=>adapter.selectTeamMode!(id,enabled),
      requestDisableConfirmation:()=>setConfirm(id), dismiss:()=>setError(''),
    } as unknown as ComponentProps<typeof TeamModePane>}/>
    <TeamDisableConfirmation {...{
      t,useDisableRequest:(select:(value:object|null)=>unknown)=>select(confirm===id?{sessionId:id}:null),
      cancelDisable:()=>setConfirm(undefined),disableTeam:(session:string)=>adapter.selectTeamMode!(session,false),
    } as unknown as ComponentProps<typeof TeamDisableConfirmation>}/>
    {error && <div role="alert">{error}</div>}
  </>
}

export function PlanSeat({ t }: { t: (key: string) => string }) {
  const { adapter, snapshot } = useMode()
  const sessionId = snapshot.sessionId
  const locked = !snapshot.connected || snapshot.locked === true || !sessionId || !adapter?.exitPlan
  return <PlanChip key={sessionId} t={t as never} locked={Boolean(locked)} useProjection={(() => snapshot.plan) as never}
    exitPlanMode={async () => {
      if (!adapter?.exitPlan || !sessionId) return '当前会话服务不可用'
      const current = adapter.getSnapshot()
      const plan = current.plan
      if (current.sessionId !== sessionId || !current.connected || current.locked || !plan || !(plan.pending ? !plan.active : plan.active)) return '当前会话服务不可用'
      return adapter.exitPlan(sessionId)
    }} />
}

export function PermissionSeat({ t }: { t: (key: string, params?: Record<string, unknown>) => string }) {
  const { adapter, snapshot } = useMode()
  const sessionId = snapshot.sessionId
  const locked = !snapshot.connected || snapshot.locked === true || !sessionId || !adapter?.selectPermission
  return <PermissionSelect key={sessionId} t={t as never} locked={Boolean(locked)}
    useProjection={(() => snapshot.permissions) as never}
    usePermissionCatalog={((selector: (value: { value: PermissionCatalog | null }) => unknown) => selector({ value: snapshot.permissionCatalog ?? null })) as never}
    select={async value => {
      if (!adapter?.selectPermission || !sessionId) return false
      const current = adapter.getSnapshot()
      if (current.sessionId !== sessionId || !current.connected || current.locked || !current.permissionCatalog?.options.some(option => option.value === value)) return false
      return adapter.selectPermission(sessionId, value)
    }} />
}

export function GoalSeat({ t }: { t: (key: string) => string }) {
  const { adapter, snapshot } = useMode()
  const sessionId = snapshot.sessionId
  const goal = snapshot.goal
  const activation = snapshot.goalActivation?.id === goal?.id && snapshot.goalActivation?.revision === goal?.revision
    ? snapshot.goalActivation?.activation : undefined
  const locked = !snapshot.connected || snapshot.locked === true || !sessionId || !goal || !adapter?.mutateGoal
  const act = async (action: 'edit' | 'pause' | 'resume' | 'clear', objective?: string): Promise<GoalResult> => {
    if (!adapter?.mutateGoal || !sessionId || !goal) return unavailable
    const current = adapter.getSnapshot()
    if (!current.connected || current.locked || current.sessionId !== sessionId || current.goal?.id !== goal.id || current.goal.revision !== goal.revision) return unavailable
    try { return await adapter.mutateGoal(sessionId, { id: goal.id, revision: goal.revision }, action, objective) }
    catch (reason) { return { ok: false, error: { code: 'transport-error', message: reason instanceof Error ? reason.message : String(reason) } } }
  }
  return <fieldset disabled={Boolean(locked)} style={{ border: 0, margin: 0, padding: 0 }}>
    <GoalBar key={sessionId} t={t as never} goal={goal as never} activation={activation}
      onEdit={value => act('edit', value) as never} onPause={() => act('pause') as never}
      onResume={() => act('resume') as never} onClear={() => act('clear') as never} />
  </fieldset>
}

function Root({ renderSlot }: { renderSlot: (key: string, owner: object) => ReactNode }) {
  return <>{renderSlot('natsum.mode.goal', {})}{renderSlot('natsum.mode.plan', {})}{renderSlot('natsum.mode.permission', {})}</>
}

/** Reuses the three original Dumps controls through real Cordis slot registrations. */
export function DumpsModeControls({ adapter }: { adapter?: DumpsModeAdapter }) {
  const [tree, setTree] = useState<ReactNode>()
  const [error, setError] = useState<string>()
  const source = useSource(adapter)
  const status = useSyncExternalStore(source.subscribe, source.getSnapshot, source.getSnapshot)
  useEffect(() => {
    const ctx = new Context()
    let cancelled = false
    void (async () => {
      try {
        await ctx.plugin(SlotRegistry).await()
        if (cancelled) return
        const slots = ctx.get('slots') as SlotRegistry
        slots.install(createSlotRenderer())
        const absent = { hooks: {}, keyedHooks: {}, props: {} }
        const absentSource = { getSnapshot: () => absent, subscribe: () => () => {} }
        slots.installScope('session', { current: absentSource, bindingSource: target => {
          if (target !== undefined) throw new Error('此宿主没有 Dumps Session 作用域。')
          return absentSource
        }, renderArea: (_binding, props) => props.empty?.() ?? null })
        const dictionaries: Record<string, Record<string, string>> = { plan: planZh, goal: goalZh, permission: accessZh }
        const revision = { revision: 0 }
        slots.installLocale({ getSnapshot: () => revision, subscribe: () => () => {}, bind: namespace => (key, params) => {
          let text = dictionaries[namespace]?.[key] ?? key
          for (const [name, value] of Object.entries(params ?? {})) text = text.replaceAll(`{${name}}`, String(value))
          return text
        } })
        installIconSprite(ctx, undefined)
        const register = (options: object, component: unknown) =>
          (slots.register as (options: object, component: unknown) => () => void)(options, component)
        register({ name: 'root', children: {
          'natsum.mode.plan': { kind: 'single', scope: 'root' },
          'natsum.mode.goal': { kind: 'single', scope: 'root' },
          'natsum.mode.permission': { kind: 'single', scope: 'root' },
        } }, Root)
        register({ name: 'natsum.mode.plan', locale: 'plan' }, PlanSeat)
        register({ name: 'natsum.mode.goal', locale: 'goal' }, GoalSeat)
        register({ name: 'natsum.mode.permission', locale: 'permission' }, PermissionSeat)
        if (!cancelled) setTree(slots.renderSlot('root', {}))
      } catch (reason) { if (!cancelled) setError(reason instanceof Error ? reason.message : String(reason)) }
    })()
    return () => { cancelled = true; void ctx.fiber.dispose().catch(console.error) }
  }, [])
  if (error) return <div role="alert">模式插件不可用：{error}</div>
  return <ModeAdapterContext.Provider value={adapter}>{!status.connected && <span role="status">模式服务未连接</span>}{tree}</ModeAdapterContext.Provider>
}

/** Reuse the native permission menu in Gloom's composer, bound to the same session. */
export function ComposerPermission({adapter}: {adapter: DumpsModeAdapter}) {
  const labels = /^en\b/i.test(document.documentElement.lang) ? accessEn : accessZh
  const t = (key: string, params?: Record<string, unknown>) => {
    let label: string = (labels as Record<string,string>)[key] ?? key
    for (const [name, value] of Object.entries(params ?? {})) label = label.replaceAll('{' + name + '}', String(value))
    return label
  }
  useEffect(() => {
    const context = new Context()
    installIconSprite(context, undefined)
    return () => { void context.fiber.dispose().catch(() => {}) }
  }, [])
  return <ModeAdapterContext.Provider value={adapter}><PermissionSeat t={t}/></ModeAdapterContext.Provider>
}

export function ConversationTeam({adapter}: {adapter:DumpsModeAdapter}) {
  return <ModeAdapterContext.Provider value={adapter}><TeamSeat/></ModeAdapterContext.Provider>
}
export function ConversationBadges({adapter,plan,goal}:{adapter:DumpsModeAdapter;plan:boolean;goal:boolean}) {
  return <ModeAdapterContext.Provider value={adapter}>
    {plan && <PlanSeat t={key=>(planZh as Record<string,string>)[key] ?? key}/>}
    {goal && <GoalSeat t={key=>(goalZh as Record<string,string>)[key] ?? key}/>}
  </ModeAdapterContext.Provider>
}

export function ConversationMenu({adapter,planAvailable,goalAvailable,teamAvailable,workflowAvailable,recordsAvailable,onPlan,onGoal,onWorkflow,onRecords}:{
  adapter:DumpsModeAdapter;planAvailable:boolean;goalAvailable:boolean;teamAvailable:boolean;workflowAvailable:boolean;recordsAvailable:boolean;
  onPlan:()=>void;onGoal:()=>void;onWorkflow:()=>void;onRecords:()=>void;
}) {
  const state=useSyncExternalStore(adapter.subscribe,adapter.getSnapshot,adapter.getSnapshot)
  const [open,setOpen]=useState(false)
  const anchor=useRef<HTMLButtonElement>(null)
  const invoke=(action:()=>void)=>{setOpen(false);action()}
  const locked=!state.connected || state.locked
  return <ModeAdapterContext.Provider value={adapter}>
    <Menu open={open} onClose={()=>setOpen(false)} align="start" side="top" portal
      anchor={<button ref={anchor} type="button" className={presetCss.seat} aria-haspopup="menu"
        aria-expanded={open} onClick={()=>setOpen(value=>!value)}>会话模式</button>}>
      {teamAvailable && state.teamAvailable && <TeamSeat/>}
      {planAvailable && <MenuItemButton disabled={locked} current={!!state.plan?.active} separatorBefore
        onSelect={()=>invoke(onPlan)}>{state.plan?.active?'退出计划模式':'计划模式'}</MenuItemButton>}
      {goalAvailable && !state.goal && <MenuItemButton disabled={locked} onSelect={()=>invoke(onGoal)}>设定会话目标</MenuItemButton>}
      {workflowAvailable && <MenuItemButton onSelect={()=>invoke(onWorkflow)}>工作流</MenuItemButton>}
      {recordsAvailable && <MenuItemButton onSelect={()=>invoke(onRecords)}>运行记录</MenuItemButton>}
    </Menu>
  </ModeAdapterContext.Provider>
}
