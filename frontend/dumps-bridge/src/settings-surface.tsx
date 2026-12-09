import { useEffect, useMemo, useRef, useState, useSyncExternalStore, type ReactNode } from 'react'
import { Context } from '@dumps/cordis'
import { installIconSprite } from '../../references/dumps/packages/client/ui-theme/src/client/icon-sprite.ts'
import { AgentLoopCard } from '../../references/dumps/packages/client/ui-settings-agent-loop/src/client/AgentLoopCard.tsx'
import { AgentLoopCardController } from '../../references/dumps/packages/client/ui-settings-agent-loop/src/client/agent-loop-card-controller.ts'
import { zh as loopZh, formLabels as loopLabels } from '../../references/dumps/packages/client/ui-settings-agent-loop/src/client/locales.ts'
import { ShellCard } from '../../references/dumps/packages/client/ui-settings-shell/src/client/ShellCard.tsx'
import { ShellCardController } from '../../references/dumps/packages/client/ui-settings-shell/src/client/shell-card-controller.ts'
import { zh as shellZh, formLabels as shellLabels } from '../../references/dumps/packages/client/ui-settings-shell/src/client/locales.ts'
import { SubagentLimitsFields } from '../../references/dumps/packages/client/ui-settings-subagent/src/client/SubagentLimitsFields.tsx'
import { SubagentLimitsCardController } from '../../references/dumps/packages/client/ui-settings-subagent/src/client/subagent-limits-card-controller.ts'
import { SubagentModelSelectionFields } from '../../references/dumps/packages/client/ui-settings-subagent/src/client/SubagentModelSelectionFields.tsx'
import { SubagentModelSelectionCardController, type SubagentModelSelectionCardState, type SubagentModelSelectionSettings } from '../../references/dumps/packages/client/ui-settings-subagent/src/client/subagent-model-selection-card-controller.ts'
import { zh as subagentZh, formLabels as subagentLabels } from '../../references/dumps/packages/client/ui-settings-subagent/src/client/locales.ts'
import { WebSearchCard, type WebSearchCardProps } from '../../references/dumps/packages/client/ui-settings-web-search/src/client/WebSearchCard.tsx'
import { zh as webZh, formLabels as webLabels } from '../../references/dumps/packages/client/ui-settings-web-search/src/client/locales.ts'
import { GeneralSection, type GeneralSectionComponentProps } from '../../references/dumps/packages/client/ui-settings-general/src/client/GeneralSection.tsx'
import { SettingsForm } from '../../references/dumps/packages/client/ui-primitives/src/client/settings-form/SettingsForm.tsx'
import type { SettingsFormScope, SettingsFormScopeSnapshot } from '../../references/dumps/packages/client/ui-primitives/src/client/settings-form/form-model.ts'
import './settings-surface.css'
export { DumpsChatSettings, defaultDumpsChatPreferences, getDumpsPresentationPolicy } from './chat-settings.tsx'
export type { DumpsChatPreferences } from './chat-settings.tsx'
export { DumpsPermissionDefaults } from './permission-settings.tsx'
export { DumpsTerminal } from './terminal-surface.tsx'
export type { DumpsTerminalCall } from './terminal-surface.tsx'

export type DumpsSettingsSection = 'agentLoop' | 'shell' | 'subagentLimits' | 'webSearch' | 'general'
export interface DumpsPreferenceSnapshot { revision: number; values: Record<string, unknown> }
export interface DumpsPreferenceHost {
  /** values contains explicit overrides, not a simulated executor status. */
  getSnapshot(): DumpsPreferenceSnapshot
  subscribe(listener: () => void): () => void
  /** null deletes an override; true requires a committed revision and a published new snapshot. */
  save(patch: Record<string, unknown>, expectedRevision: number): Promise<boolean>
}

export interface DumpsScopes {
  agentLoop?: SettingsFormScope<{maxParallelToolCalls?: number}>
  shell?: SettingsFormScope<{timeoutMs?: number; maxOutputBytes?: number}>
  subagentLimits?: SettingsFormScope<{maxDepth: number; maxActiveSubagents: number}>
  subagentModelSelection?: SettingsFormScope<SubagentModelSelectionSettings>
}

const defaults: {agentLoop: {maxParallelToolCalls: number}; shell: {timeoutMs: number; maxOutputBytes: number}; subagentLimits: {maxDepth: number; maxActiveSubagents: number}} = {
  agentLoop: {maxParallelToolCalls: 10},
  shell: {timeoutMs: 120_000, maxOutputBytes: 64_000},
  subagentLimits: {maxDepth: 1, maxActiveSubagents: 8},
}

function valid(field: string, value: unknown): boolean {
  if (typeof value !== 'number' || !Number.isFinite(value)) return false
  if (field === 'maxDepth') return Number.isSafeInteger(value) && value >= 0
  if (field === 'maxActiveSubagents') return Number.isSafeInteger(value) && value >= 1
  if (field === 'maxParallelToolCalls') return Number.isSafeInteger(value) && value >= 1
  return (field === 'timeoutMs' || field === 'maxOutputBytes') && value > 0
}

/**
 * Adapt real revisioned workspace preferences to the unmodified Dumps form
 * controllers. An omitted override resolves against the upstream Dumps default.
 * Only use these scopes for a workspace explicitly configured for Dumps.
 */
export function createDumpsScopes(host: DumpsPreferenceHost): DumpsScopes {
  function scope<T extends object>(base: T): SettingsFormScope<T> {
    const fields = new Set(Object.keys(base))
    const getSnapshot = (): SettingsFormScopeSnapshot<T> => {
      const snapshot = host.getSnapshot()
      if (!snapshot || !Number.isSafeInteger(snapshot.revision) || snapshot.revision < 0 || !snapshot.values || typeof snapshot.values !== 'object') {
        return {status: 'unavailable', value: undefined, base, user: {}, writable: false, revision: undefined}
      }
      const user = Object.fromEntries(Object.entries(snapshot.values).filter(([key, value]) => fields.has(key) && value !== null && value !== undefined))
      return {status: 'ready', value: {...base, ...user}, base, user, writable: true, revision: snapshot.revision}
    }
    return {
      getSnapshot,
      subscribe: listener => host.subscribe(listener),
      async mutate(ops, expectedRevision) {
        const current = getSnapshot()
        if (current.status !== 'ready' || expectedRevision === undefined || current.revision !== expectedRevision) return false
        const patch: Record<string, unknown> = {}
        for (const op of ops) {
          if (op.path.length !== 1 || !fields.has(op.path[0])) return false
          const field = op.path[0]
          if (op.op === 'unset') patch[field] = null
          else {
            if (!valid(field, op.value)) return false
            patch[field] = op.value
          }
        }
        try { return Object.keys(patch).length > 0 && await host.save(patch, expectedRevision) === true }
        catch { return false }
      },
    }
  }
  const modelFields = {enabled: 'subagentModelSelectionEnabled', allowedModels: 'subagentAllowedModels', defaultModel: 'subagentDefaultModel'} as const
  const route = (value: unknown): value is {provider: string; model: string} => {
    if (!value || typeof value !== 'object' || Array.isArray(value)) return false
    const item = value as Record<string, unknown>
    return Object.keys(item).length === 2 && typeof item.provider === 'string' && item.provider.length > 0 && item.provider.length <= 256
      && typeof item.model === 'string' && item.model.length > 0 && item.model.length <= 256
      && !/[\u0000-\u001f\u007f]/.test(item.provider + item.model)
  }
  const modelScope: SettingsFormScope<SubagentModelSelectionSettings> = {
    getSnapshot() {
      const snapshot = host.getSnapshot()
      const base = {enabled: false, allowedModels: []}
      if (!snapshot || !Number.isSafeInteger(snapshot.revision) || snapshot.revision < 0 || !snapshot.values || typeof snapshot.values !== 'object') {
        return {status: 'unavailable', value: undefined, base, user: {}, writable: false, revision: undefined}
      }
      const user: Record<string, unknown> = {}
      for (const [key, hostKey] of Object.entries(modelFields)) {
        const value = snapshot.values[hostKey]
        if (value !== null && value !== undefined) user[key] = value
      }
      // Reject malformed saved data instead of letting the original controller
      // interpret it as a successful empty catalog or valid model preference.
      if ((user.enabled !== undefined && typeof user.enabled !== 'boolean')
        || (user.allowedModels !== undefined && (!Array.isArray(user.allowedModels) || user.allowedModels.length > 128 || !user.allowedModels.every(route)
          || new Set(user.allowedModels.map(item => `${item.provider}\u0000${item.model}`)).size !== user.allowedModels.length))
        || (user.defaultModel !== undefined && !route(user.defaultModel))) {
        return {status: 'unavailable', value: undefined, base, user: {}, writable: false, revision: snapshot.revision}
      }
      return {status: 'ready', value: {...base, ...user} as SubagentModelSelectionSettings, base, user, writable: true, revision: snapshot.revision}
    },
    subscribe: listener => host.subscribe(listener),
    async mutate(ops, expectedRevision) {
      const current = modelScope.getSnapshot()
      if (current.status !== 'ready' || expectedRevision === undefined || current.revision !== expectedRevision) return false
      const patch: Record<string, unknown> = {}
      for (const op of ops) {
        if (op.path.length !== 1 || !(op.path[0] in modelFields)) return false
        const field = op.path[0] as keyof typeof modelFields
        if (op.op === 'unset') { patch[modelFields[field]] = null; continue }
        if (field === 'enabled' && typeof op.value !== 'boolean') return false
        if (field === 'defaultModel' && !route(op.value)) return false
        if (field === 'allowedModels') {
          if (!Array.isArray(op.value) || op.value.length > 128 || !op.value.every(route)) return false
          if (new Set(op.value.map(item => `${item.provider}\u0000${item.model}`)).size !== op.value.length) return false
        }
        patch[modelFields[field]] = op.value
      }
      const enabled = Object.hasOwn(patch, 'subagentModelSelectionEnabled') ? patch.subagentModelSelectionEnabled ?? false : current.value?.enabled
      const allowed = Object.hasOwn(patch, 'subagentAllowedModels') ? patch.subagentAllowedModels ?? [] : current.value?.allowedModels
      if (enabled === true && (!Array.isArray(allowed) || allowed.length === 0)) return false
      try { return Object.keys(patch).length > 0 && await host.save(patch, expectedRevision) === true }
      catch { return false }
    },
  }
  return {agentLoop: scope(defaults.agentLoop), shell: scope(defaults.shell), subagentLimits: scope(defaults.subagentLimits), subagentModelSelection: modelScope}
}

const translate = (dictionary: Record<string, string>) => (key: string, values?: Record<string, unknown>) => {
  let result = dictionary[key] ?? key
  if (values) for (const [name, value] of Object.entries(values)) result = result.replaceAll(`{${name}}`, String(value))
  return result
}
const loopT = translate(loopZh), shellT = translate(shellZh), subagentT = translate(subagentZh), webT = translate(webZh)
const unavailable = {available: false, writable: false, dirty: false, invalid: false, saving: false, failed: false}

function Unavailable({labels}: {labels: ReturnType<typeof loopLabels>}) {
  // This is the original Dumps unavailable state, not synthetic settings.
  return <SettingsForm labels={labels} state={unavailable} onSave={() => {}} onDiscard={() => {}}>{null}</SettingsForm>
}

function useController<S, C extends {dispose(): void}>(scope: S, create: (scope: S) => C): C | undefined {
  const [binding, setBinding] = useState<{scope: S; controller: C}>()
  useEffect(() => {
    const controller = create(scope)
    setBinding({scope, controller})
    return () => controller.dispose()
  }, [scope, create])
  return binding?.scope === scope ? binding.controller : undefined
}
const createLoop = (scope: NonNullable<DumpsScopes['agentLoop']>) => new AgentLoopCardController(scope)
const createShell = (scope: NonNullable<DumpsScopes['shell']>) => new ShellCardController(scope)
const createLimits = (scope: NonNullable<DumpsScopes['subagentLimits']>) => new SubagentLimitsCardController(scope)

function AgentLoop({scope}: {scope: NonNullable<DumpsScopes['agentLoop']>}) {
  const controller = useController(scope, createLoop)
  return controller ? <AgentLoopBody controller={controller} /> : <p role="status">正在加载设置…</p>
}
function AgentLoopBody({controller}: {controller: AgentLoopCardController}) {
  const face = controller.inject()
  const store = face.hooks.agentLoopCard
  const useAgentLoopCard = <T,>(select: (value: ReturnType<typeof store.getSnapshot>) => T): T =>
    select(useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot))
  return <AgentLoopCard {...face} view="page" t={loopT} useAgentLoopCard={useAgentLoopCard} />
}

function Shell({scope}: {scope: NonNullable<DumpsScopes['shell']>}) {
  const controller = useController(scope, createShell)
  return controller ? <ShellBody controller={controller} /> : <p role="status">正在加载设置…</p>
}
function ShellBody({controller}: {controller: ShellCardController}) {
  const face = controller.inject()
  const store = face.hooks.shellCard
  const useShellCard = <T,>(select: (value: ReturnType<typeof store.getSnapshot>) => T): T =>
    select(useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot))
  return <ShellCard {...face} view="page" t={shellT} useShellCard={useShellCard} />
}

function SubagentLimits({scope}: {scope: NonNullable<DumpsScopes['subagentLimits']>}) {
  const controller = useController(scope, createLimits)
  return controller ? <SubagentLimitsBody controller={controller} /> : <p role="status">正在加载设置…</p>
}
function SubagentLimitsBody({controller}: {controller: SubagentLimitsCardController}) {
  const face = controller.inject()
  const store = face.hooks.subagentLimitsCard
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot)
  return <SettingsForm labels={subagentLabels(subagentT)} state={state} onSave={face.save} onDiscard={face.discard}>
    <SubagentLimitsFields t={subagentT} state={state} edit={face.edit} resetField={face.resetField} />
  </SettingsForm>
}

/** Optional exact-model picker is owned by its real catalog and save controller. */
export interface DumpsSubagentModelSettings {
  state: SubagentModelSelectionCardState
  toggleEnabled(): void
  toggleModel(key: string): void
  retryCatalog(): void
  selectDefault(key: string | undefined): void
  save(): void
  discard(): void
}
export interface DumpsCatalogModel {id: string; name: string; provider: string; efforts: readonly string[]; defaultEffort?: string | null; loaded: boolean}

function catalogGroups(models: readonly DumpsCatalogModel[]) {
  const groups = new Map<string, {id: string; name: string; models: {id: string; name: string; reasoning: {efforts: {id: string; name: string}[]; defaultEffort?: string}}[]}>()
  for (const model of models) {
    if (model.loaded !== true || typeof model.id !== 'string' || !model.id || typeof model.provider !== 'string' || !model.provider || typeof model.name !== 'string' || !model.name || !Array.isArray(model.efforts)) continue
    const group = groups.get(model.provider) ?? {id: model.provider, name: model.provider, models: []}
    if (!group.models.some(item => item.id === model.id)) {
      const efforts = model.efforts.filter((value): value is string => typeof value === 'string').map(id => ({id, name: id}))
      group.models.push({id: model.id, name: model.name, reasoning: {efforts,
        ...(model.defaultEffort && efforts.some(effort => effort.id === model.defaultEffort) ? {defaultEffort: model.defaultEffort} : {})}})
    }
    groups.set(model.provider, group)
  }
  return [...groups.values()]
}

function SubagentModels({scope, models}: {scope: NonNullable<DumpsScopes['subagentModelSelection']>; models: readonly DumpsCatalogModel[]}) {
  const modelsRef = useRef(models)
  modelsRef.current = models
  const context = useMemo(() => ({remote: {models: {catalog: async () => ({ok: true, value: {groups: catalogGroups(modelsRef.current), failures: []}})}}}), [])
  const create = useMemo(() => (value: NonNullable<DumpsScopes['subagentModelSelection']>) =>
    new SubagentModelSelectionCardController(value, context as never), [context])
  const controller = useController(scope, create)
  // Primitive fingerprint avoids refresh loops if a host reconstructs an
  // equivalent models array while the original controller publishes state.
  const fingerprint = JSON.stringify(models.map(model => [model.id, model.name, model.provider, model.efforts, model.defaultEffort, model.loaded]))
  useEffect(() => { controller?.refreshCatalog() }, [controller, fingerprint])
  return controller ? <SubagentModelsBody controller={controller} /> : <p role="status">正在加载模型设置…</p>
}
function SubagentModelsBody({controller}: {controller: SubagentModelSelectionCardController}) {
  const face = controller.inject()
  const store = face.hooks.subagentModelSelectionCard
  const state = useSyncExternalStore(store.subscribe, store.getSnapshot, store.getSnapshot)
  return <SettingsForm labels={subagentLabels(subagentT)} state={state} onSave={face.save} onDiscard={face.discard}>
    <SubagentModelSelectionFields t={subagentT} state={state} {...face} />
  </SettingsForm>
}
export interface DumpsSettingsSurfaceProps {
  scopes?: DumpsScopes
  section: DumpsSettingsSection
  modelSelection?: DumpsSubagentModelSettings
  /** A successfully retrieved live catalog. Omit while the catalog is unknown. */
  models?: readonly DumpsCatalogModel[]
  /** Fully bound original component; omit until search providers and credentials are actually supported. */
  webSearch?: WebSearchCardProps
  /** Fully bound original GeneralSection; Gloom's own general settings remain authoritative until provided. */
  general?: GeneralSectionComponentProps
}

export function DumpsSettingsSurface({scopes, section, modelSelection, models, webSearch, general}: DumpsSettingsSurfaceProps) {
  useEffect(() => {
    const ctx = new Context()
    installIconSprite(ctx, undefined)
    return () => { void ctx.fiber.dispose().catch(() => {}) }
  }, [])
  let title: string, description: string, body: ReactNode
  if (section === 'agentLoop') {
    title = loopT('title'); description = loopT('description')
    body = scopes?.agentLoop ? <AgentLoop scope={scopes.agentLoop} /> : <Unavailable labels={loopLabels(loopT)} />
  } else if (section === 'shell') {
    title = shellT('title'); description = shellT('description')
    body = scopes?.shell ? <Shell scope={scopes.shell} /> : <Unavailable labels={shellLabels(shellT)} />
  } else if (section === 'subagentLimits') {
    title = subagentT('subagentTitle'); description = subagentT('subagentDescription')
    body = <>
      {scopes?.subagentLimits ? <SubagentLimits scope={scopes.subagentLimits} /> : <Unavailable labels={subagentLabels(subagentT)} />}
      {(modelSelection || (scopes?.subagentModelSelection && models !== undefined)) && <div className="natsum-dumps-settings__subsection">
        <h3 className="natsum-dumps-settings__heading">{subagentT('subagentModelSelectionTitle')}</h3>
        {modelSelection ? <SettingsForm labels={subagentLabels(subagentT)} state={modelSelection.state} onSave={modelSelection.save} onDiscard={modelSelection.discard}>
          <SubagentModelSelectionFields t={subagentT} {...modelSelection} />
        </SettingsForm> : <SubagentModels scope={scopes!.subagentModelSelection!} models={models!} />}
        <p className="natsum-dumps-settings__note">这些设置会应用于本工作区的后续协作任务。子代理只能使用已驻留且获准的模型。</p>
      </div>}
      {!modelSelection && (!scopes?.subagentModelSelection || models === undefined) && <p className="natsum-dumps-settings__note">子代理模型选择需要真实模型目录与授权服务。</p>}
    </>
  } else if (section === 'webSearch') {
    title = webT('title'); description = webT('description')
    body = webSearch ? <WebSearchCard {...webSearch} /> : <Unavailable labels={webLabels(webT)} />
  } else {
    title = '通用'; description = 'Dumps 原生通用设置需要对应的设置服务。'
    body = general ? <GeneralSection {...general} /> : <Unavailable labels={loopLabels(loopT)} />
  }
  return <section className="natsum-dumps-settings" data-natsum-dumps-settings={section}>
    <h2 className="natsum-dumps-settings__heading">{title}</h2>
    <p className="natsum-dumps-settings__description">{description}</p>
    {body}
  </section>
}
