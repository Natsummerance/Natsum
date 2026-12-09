import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'
import { dumpsTrajectoryAliases, dumpsTrajectoryResolver } from './vite.mjs'

const here = dirname(fileURLToPath(import.meta.url))

/** Use this instead of dumpsTrajectoryAliases so one alias serves all bridge surfaces. */
export function dumpsSettingsAliases(hostRequire) {
  const oldPrimitives = resolve(here, 'src/trajectory-primitives.ts')
  return dumpsTrajectoryAliases(hostRequire).map(alias => alias.replacement === oldPrimitives
    ? { ...alias, replacement: resolve(here, 'src/settings-primitives.ts') }
    : alias)
}
export { dumpsTrajectoryResolver }
