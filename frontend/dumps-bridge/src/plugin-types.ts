export type NatsumPluginId = 'ui-sidebar-files' | 'ui-sidebar-terminal' | 'ui-plan' | 'ui-goal' | 'ui-trajectory' | 'ui-permission-presets'
export type NatsumPluginEnabled = Partial<Record<NatsumPluginId, boolean>>

/** Host-reported status for one actual integrated module. */
export interface NatsumPluginRecord {
  id: NatsumPluginId
  name: string
  description?: string
  enabled: boolean
  /** Actual runtime phase; null means known not running. */
  phase: 'pending' | 'loading' | 'active' | 'failed' | 'unloading' | null
  /** True only while a real enable/disable command is in flight. */
  busy?: boolean
  /** Host can refuse switching a built-in or unavailable module. */
  canToggle?: boolean
  error?: string
}
