import { createRequire } from 'node:module'
import { dirname, resolve, join } from 'node:path'
import { fileURLToPath } from 'node:url'
const here = dirname(fileURLToPath(import.meta.url))
const root = resolve(here, '../..')
const require = createRequire(join(root, 'frontend/gloom-app/package.json'))
const esbuild = require('esbuild')
const sharedRoot = join(root, 'upstream/zcode/packages/shared')
const shared = require(join(sharedRoot, 'package.json'))
await esbuild.build({
  entryPoints: [join(here, 'machine-entry.ts')], outfile: join(here, 'machine.mjs'),
  bundle: true, platform: 'node', format: 'esm', target: 'node20',
  nodePaths: [join(root, 'frontend/gloom-app/node_modules')],
  plugins: [{name:'zcode-source', setup(build) {
    build.onResolve({filter: /^@zcode\/model-option-map$/}, () => ({path:join(root, 'upstream/zcode/packages/model-option-map/src/index.ts')}))
    build.onResolve({filter: /^@zcode\/session-control\/contracts$/}, () => ({path:join(root, 'upstream/zcode/packages/session-control/src/contract.ts')}))
    build.onResolve({filter: /^@zcode\/contracts$/}, () => ({path:join(here, 'contracts-entry.ts')}))
    build.onResolve({filter: /^@zcode\/shared(?:\/.*)?$/}, args => {
      const key = args.path === '@zcode/shared' ? '.' : '.' + args.path.slice('@zcode/shared'.length)
      const target = shared.exports[key]
      if (!target) return {errors:[{text:`Missing ZCode source export: ${args.path}`} ]}
      return {path:join(sharedRoot,target)}
    })
  }}],
})
