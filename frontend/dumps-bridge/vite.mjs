import { fileURLToPath } from 'node:url'
import { resolve, dirname } from 'node:path'

const here = dirname(fileURLToPath(import.meta.url))
const ref = resolve(here, '../references/dumps')
const upstream = resolve(here, 'upstream')

/** Pass createRequire(hostPackageJson) so all browser React imports share the host's instance. */
export function dumpsFileTreeAliases(hostRequire) {
  return [
    { find: /^react$/, replacement: hostRequire.resolve('react') },
    { find: /^react\/jsx-runtime$/, replacement: hostRequire.resolve('react/jsx-runtime') },
    { find: /^react\/jsx-dev-runtime$/, replacement: hostRequire.resolve('react/jsx-dev-runtime') },
    { find: /^react-dom$/, replacement: hostRequire.resolve('react-dom') },
    { find: /^clsx$/, replacement: hostRequire.resolve('clsx') },
    { find: /^zustand\/vanilla$/, replacement: hostRequire.resolve('zustand/vanilla') },
    { find: /^zustand\/middleware$/, replacement: hostRequire.resolve('zustand/middleware') },
    { find: /^immer$/, replacement: hostRequire.resolve('immer') },
    { find: /^use-sync-external-store\/shim\/with-selector$/, replacement: hostRequire.resolve('use-sync-external-store/shim/with-selector') },
    { find: /^@dumps\/cordis$/, replacement: resolve(upstream, 'vendor/cordis/src/index.ts') },
    { find: /^@dumps\/cosmokit$/, replacement: resolve(upstream, 'vendor/cosmokit/src/index.ts') },
    { find: /^@dumps\/dumps-util-workspace-path$/, replacement: resolve(upstream, 'packages/util/workspace-path/src/index.ts') },
    { find: /^@dumps\/dumps-util-values$/, replacement: resolve(upstream, 'packages/util/values/src/index.ts') },
    { find: /^@dumps\/dumps-util-code-language$/, replacement: resolve(upstream, 'packages/util/code-language/src/index.ts') },
    { find: /^@dumps\/dumps-util-text-search$/, replacement: resolve(upstream, 'packages/util/text-search/src/index.ts') },
    { find: /^@dumps\/dumps-official-bundles$/, replacement: resolve(upstream, 'packages/util/official-bundles/src/index.ts') },
    { find: /^@dumps\/dumps-client-store$/, replacement: resolve(ref, 'packages/client/store/src/index.ts') },
    { find: /^@dumps\/dumps-client-ui-slots\/client$/, replacement: resolve(ref, 'packages/client/ui-slots/src/client/index.ts') },
    { find: /^@dumps\/dumps-client-ui-primitives\/client$/, replacement: resolve(here, 'src/primitives.ts') },
  ]
}

/** Add the upstream trajectory primitives when the host actually uses them. */
export function dumpsTrajectoryAliases(hostRequire) {
  return [{ find: /^simple-icons$/, replacement: resolve(upstream, 'external/simple-icons/index.mjs') }, ...dumpsFileTreeAliases(hostRequire).map(alias =>
    alias.replacement === resolve(here, 'src/primitives.ts')
      ? { ...alias, replacement: resolve(here, 'src/trajectory-primitives.ts') }
      : alias)]
}

/** Resolve browser dependencies of the source snapshot from the host installation. */
export function dumpsTrajectoryResolver(hostRequire) {
  return {
    name: 'natsum-dumps-trajectory-dependencies',
    enforce: 'pre',
    resolveId(id, importer) {
      if (id === './terminal-cursor.ts' && importer === resolve(ref, 'packages/client/ui-sidebar-terminal/src/client/terminal.tsx')) return resolve(here, 'src/terminal-cursor.ts')
      if (importer?.startsWith(resolve(ref, 'packages/client/ui-chat/src/client') + '/') && /^(\.\.\/)+chat-settings\.ts$/.test(id)) return resolve(here, 'src/chat-settings-runtime.ts')
      if (id === './GoalBar.tsx' && importer === resolve(ref, 'packages/client/ui-goal/src/client/index.ts')) return resolve(here, 'src/GoalBarManual.tsx')
      if (!importer || (!importer.startsWith(ref + '/') && !importer.startsWith(here + '/'))) return null
      if (id.startsWith('.') || id.startsWith('/') || id.startsWith('@dumps/') || id.startsWith('react')) return null
      try { return hostRequire.resolve(id) } catch { return null }
    },
  }
}
