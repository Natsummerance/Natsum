import { useMemo, useState } from 'react'
import type { PackageRow } from '../../references/dumps/packages/client/ui-plugin-manager/src/client/manager-store.ts'
import { zh } from '../../references/dumps/packages/client/ui-plugin-manager/src/client/locales.ts'
import { RowsSection } from './PluginRowsOriginal.tsx'
import type { NatsumPluginId, NatsumPluginRecord } from './plugin-types.ts'
import './dumps-theme.css'

export type { NatsumPluginId, NatsumPluginRecord } from './plugin-types.ts'

export interface DumpsPluginManagerProps {
  /** Only modules actually registered with Natsum, including live runtime phase. */
  plugins: readonly NatsumPluginRecord[]
  /** Host owns persistence, activation and the resulting updated props. */
  onSetEnabled?: (id: NatsumPluginId, enabled: boolean) => void | boolean | Promise<void | boolean>
}

const translate = (key: string, params?: Record<string, unknown>) => {
  let text = (zh as Record<string, string>)[key] ?? key
  for (const [name, value] of Object.entries(params ?? {})) text = text.replaceAll(`{${name}}`, String(value))
  return text
}

/** Original Dumps plugin row list, detail row and switch driven by host-owned state. */
export function DumpsPluginManager({ plugins, onSetEnabled }: DumpsPluginManagerProps) {
  const [selected, setSelected] = useState<NatsumPluginId>()
  const [error, setError] = useState<string>()
  const rows = useMemo<readonly PackageRow[]>(() => plugins.map(plugin => ({
    rowId: plugin.id,
    moduleName: plugin.id,
    ...(plugin.canToggle === true && onSetEnabled ? { entryId: plugin.id as PackageRow['entryId'] } : {}),
    meta: { title: plugin.name, ...(plugin.description ? { description: plugin.description } : {}) },
    enabled: plugin.enabled,
    phase: plugin.phase,
    ...(plugin.error ? { diagnostic: plugin.error } : {}),
  })), [plugins, onSetEnabled])
  const selectedRow = rows.find(row => row.rowId === selected)
  const busy = (row: PackageRow) => plugins.find(plugin => plugin.id === row.rowId)?.busy === true
  const toggle = { busy, onSetEnabled: (row: PackageRow, enabled: boolean) => {
    const record = plugins.find(plugin => plugin.id === row.rowId)
    if (!record || record.canToggle !== true || record.busy || !onSetEnabled) return
    setError(undefined)
    void Promise.resolve().then(() => onSetEnabled(record.id, enabled))
      .then(result => { if (result === false) setError('插件服务未接受更改') })
      .catch(reason => { setError(reason instanceof Error ? reason.message : String(reason)) })
  } }
  const resolveText = (text: string | Record<string, string>) => typeof text === 'string' ? text : text.zh ?? text.en ?? Object.values(text)[0] ?? ''
  return <div className="natsum-dumps-theme">
    {selectedRow && <button type="button" onClick={() => setSelected(undefined)}>返回插件列表</button>}
    {error && <p role="alert">插件状态未更改：{error}</p>}
    <RowsSection rows={selectedRow ? [selectedRow] : rows} t={translate as never} resolveText={resolveText as never} toggle={toggle}
      configure={selectedRow ? undefined : { has: () => true, open: row => setSelected(row.rowId as NatsumPluginId) }} />
  </div>
}
