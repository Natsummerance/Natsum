import { Context } from '@dumps/cordis'
import { createContext, useContext, useEffect, useState, type ReactNode } from 'react'
import { SlotRegistry } from '../../references/dumps/packages/client/ui-renderer/src/client/registry.ts'
import { createSlotRenderer } from '../../references/dumps/packages/client/ui-renderer/src/client/scoped-slots.tsx'
import { FileTree, type FileTreeInput } from '../../references/dumps/packages/client/ui-sidebar-files/src/client/FileTree.tsx'
import { zh } from '../../references/dumps/packages/client/ui-sidebar-files/src/client/locales.ts'
import { installIconSprite } from '../../references/dumps/packages/client/ui-theme/src/client/icon-sprite.ts'

export type { FileTreeInput, TreeEntry, TreeDirectoryState } from '../../references/dumps/packages/client/ui-sidebar-files/src/client/FileTree.tsx'

const Input = createContext<FileTreeInput | undefined>(undefined)

// Real renderer supplies renderFactorySlot and the FileTree's factory seats.
function TreeRoot({ renderFactorySlot }: { renderFactorySlot: (name: string, input: FileTreeInput) => ReactNode }) {
  const input = useContext(Input)
  return input ? renderFactorySlot('sidebar.files.tree', input) : null
}

/** Original Dumps tree and slot renderer, driven solely by the host's data and callbacks. */
export function DumpsFileTree(input: FileTreeInput) {
  const [rendered, setRendered] = useState<ReactNode>()
  const [error, setError] = useState<string>()
  useEffect(() => {
    const ctx = new Context()
    let cancelled = false
    void (async () => {
      try {
        await ctx.plugin(SlotRegistry).await()
        if (cancelled) return
        const slots = ctx.get('slots') as SlotRegistry
        slots.install(createSlotRenderer())
        // This root-scoped tree has no Dumps Session. The renderer always
        // enters session-maybe, so install an explicitly absent scope; never
        // invent a session or silently accept session-bound children.
        const absent = { hooks: {}, keyedHooks: {}, props: {} }
        const absentSource = { getSnapshot: () => absent, subscribe: () => () => {} }
        slots.installScope('session', {
          current: absentSource,
          bindingSource: (target) => {
            if (target !== undefined) throw new Error('此文件树宿主没有 Dumps Session 适配器。')
            return absentSource
          },
          renderArea: (_binding, props) => props.empty?.() ?? null,
        })
        const snapshot = { revision: 0 }
        slots.installLocale({
          getSnapshot: () => snapshot,
          subscribe: () => () => {},
          bind: () => (key: string, params?: Record<string, unknown>) => {
            let text = (zh as Record<string, string>)[key] ?? key
            for (const [name, value] of Object.entries(params ?? {})) text = text.replaceAll(`{${name}}`, String(value))
            return text
          },
        })
        installIconSprite(ctx, undefined)
        slots.registerFactory({ name: 'sidebar.files.tree', scope: 'root', locale: 'sidebarFiles', slots: { accessory: { scope: 'root' } } }, FileTree)
        slots.register({ name: 'root' }, TreeRoot as never)
        if (!cancelled) setRendered(slots.renderSlot('root', {}))
      } catch (reason) {
        if (!cancelled) setError(reason instanceof Error ? reason.message : String(reason))
      }
    })()
    return () => { cancelled = true; void ctx.fiber.dispose().catch(console.error) }
  }, [])
  if (error) return <div role="alert">{error}</div>
  return <Input.Provider value={input}>{rendered}</Input.Provider>
}
