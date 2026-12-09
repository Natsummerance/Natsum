import { existsSync, mkdirSync, realpathSync, symlinkSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { spawnSync } from 'node:child_process'

const root = dirname(fileURLToPath(import.meta.url))
const workspace = resolve(root, '../..')
const modules = join(root, 'node_modules')
const link = (target, path) => {
  if (!existsSync(target)) throw new Error(`Missing existing project dependency: ${target}`)
  mkdirSync(dirname(path), { recursive: true })
  if (existsSync(path)) {
    if (realpathSync(path) !== realpathSync(target)) throw new Error(`Dependency path already points elsewhere: ${path}`)
    return
  }
  symlinkSync(relative(dirname(path), target), path, 'dir')
}
for (const name of ['typescript','yaml','zod','ajv'])
  link(join(workspace, 'frontend/gloom-app/node_modules',name), join(modules,name))
link(join(workspace, 'frontend/gloom-app/node_modules/@types/node'), join(modules, '@types/node'))
link(join(root, 'vendor/dynamic-workflow'), join(modules, '@zcode/dynamic-workflow'))
const commands = [
  ['vendor/dynamic-workflow/scripts/generate-libs.mjs'],
  ['node_modules/typescript/bin/tsc', '-p', 'vendor/dynamic-workflow/tsconfig.json'],
  ['node_modules/typescript/bin/tsc', '-p', 'vendor/dynamic-workflow-runtime/tsconfig.json'],
]
for (const args of commands) {
  const child = spawnSync(process.execPath, args, { cwd: root, stdio: 'inherit' })
  if (child.error) throw child.error
  if (child.status !== 0) process.exit(child.status ?? 1)
}
