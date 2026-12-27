// The settings editor keeps Gloom's user file. Workspace review and execution
// must discover the same declarations and the same *private* trust records.
import { lstat } from 'node:fs/promises'
import { join } from 'node:path'
import { createHooksService, createZCodeHooksService } from './upstream-services.mjs'

export function workspaceHookSettings() {
  const legacy = createHooksService(), native = createZCodeHooksService()
  async function sources(params) {
    const original = await legacy.loadHooks(params)
    if (params.scope === 'user') return { original }
    const canonical = await native.loadHooks(params)
    if (!canonical.workspaceHookSnapshot && original.workspaceHookSnapshot) {
      // Never migrate a pre-existing .gloom project or transfer its trust.
      return { original }
    }
    return { original, canonical }
  }
  return {
    async loadHooks(params) {
      const { original, canonical } = await sources(params)
      if (!canonical) return original
      const hooks = [...canonical.hooks.filter(h => h.workspaceHook), ...original.hooks.filter(h => !h.workspaceHook)]
      return { hooks, hooksEnabled: hooks.some(h => h.enabled),
        ...(canonical.workspaceHookSnapshot ? { workspaceHookSnapshot:canonical.workspaceHookSnapshot } : {}),
        ...(canonical.trustStoreCorrupt ? { trustStoreCorrupt:true } : {}) }
    },
    async saveHooks(params) {
      const { canonical } = await sources(params)
      if (!canonical) return legacy.saveHooks(params)
      const dir = join(params.workspacePath, '.zcode')
      for (const file of [dir,join(dir,'config.json')]) {
        try {
          if ((await lstat(file)).isSymbolicLink()) throw Error('Hook configuration cannot be a symlink')
        } catch (error) {
          if (error.code !== 'ENOENT') throw error
        }
      }
      await native.saveHooks(params)
      await legacy.saveHooks({ ...params, scope:'user' })
    },
  }
}
