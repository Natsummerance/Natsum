import { createRequire } from 'node:module'
import { dirname, resolve, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { existsSync } from 'node:fs'
const here = dirname(fileURLToPath(import.meta.url)), root=resolve(here,'../..')
const require=createRequire(join(root,'frontend/gloom-app/package.json'))
const esbuild=require('esbuild')
const paths=[join(root,'upstream/zcode/apps/zcode-cli/packages'), join(root,'upstream/zcode/packages')]
const resolveExport=(packageName, subpath) => {
  const pkgdir=paths.map(p=>join(p,packageName)).find(p=>existsSync(join(p,'package.json')))
  if(!pkgdir) return null
  const pkg=require(join(pkgdir,'package.json'))
  let exp=pkg.exports?.[subpath]
  if(typeof exp==='object') exp=exp.import || exp.default
  if(!exp && subpath==='.') exp=pkg.main
  if(!exp) return null
  if(exp.startsWith('./dist/')) exp=exp.replace('./dist/','./src/').replace(/\.js$/,'.ts')
  return join(pkgdir,exp)
}
await esbuild.build({entryPoints:[join(here,'adapter-entry.ts')],outfile:join(here,'adapter.mjs'),bundle:true,platform:'node',format:'esm',target:'node20',banner:{js:"import { createRequire as __natsumCreateRequire } from 'node:module'; const require = __natsumCreateRequire(import.meta.url);"},nodePaths:[join(root,'frontend/gloom-app/node_modules')],plugins:[{name:'zcode-packages',setup(b){b.onResolve({filter:/^@zcode\//},a=>{
 const matched=a.path.match(/^@zcode\/([^/]+)(.*)$/), target=resolveExport(matched[1],matched[2]?'.'+matched[2]:'.')
 return target?{path:target}:{errors:[{text:`No source export for ${a.path}`} ]}
})}}]})
