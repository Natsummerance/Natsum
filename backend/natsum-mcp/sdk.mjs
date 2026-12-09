// Use Gloom's own lockfile and installed official SDK; never read user CLI state.
import { createRequire } from 'node:module'
const local = createRequire(new URL('../../frontend/gloom-app/package.json', import.meta.url))
export const sdk = file => local('@modelcontextprotocol/sdk/' + file + '.js')
export const validator = schema => {
  const version = String(schema.$schema || '')
  const module = version.includes('2020-12') ? 'ajv/dist/2020' : version.includes('2019-09') ? 'ajv/dist/2019' : 'ajv'
  const Ajv = local(module)
  return new Ajv({ strict: false, ownProperties: true, allErrors: false, validateFormats: false,
    coerceTypes: false, removeAdditional: false, useDefaults: false }).compile(schema)
}
