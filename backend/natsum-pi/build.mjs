// Bundle the isolated Pi loop using the project's already installed esbuild.
import { mkdir } from 'node:fs/promises'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'
import { build } from '../../frontend/gloom-app/node_modules/esbuild/lib/main.js'

const here = dirname(fileURLToPath(import.meta.url))
await mkdir(resolve(here, 'dist'), { recursive: true })
await build({
  entryPoints: [resolve(here, 'main.ts')],
  outfile: resolve(here, 'dist/main.mjs'),
  bundle: true, platform: 'node', format: 'esm', target: 'node22', sourcemap: true,
  alias: {
    '@earendil-works/pi-ai': resolve(here, 'ai-facade.ts'),
    '@earendil-works/pi-schema/formats': resolve(here, 'upstream/packages/schema/src/formats/index.ts'),
    '@earendil-works/pi-schema': resolve(here, 'upstream/packages/schema/src/index.ts'),
  },
})
