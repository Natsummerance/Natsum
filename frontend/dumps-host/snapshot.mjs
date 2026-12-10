// Copy only original browser bundles and compile the upstream boot kernel. Never run the Dumps Host.
import { createRequire } from 'node:module'
import fs from 'node:fs'
import { execFileSync } from 'node:child_process'
import { createHash } from 'node:crypto'
import { dirname, resolve, join, relative } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import {wrapSnapshot,writeCarriers,adaptPresetBundle} from './embed-build.mjs'
const here = dirname(fileURLToPath(import.meta.url))
const source = resolve(process.argv[2] || join(here, '../../../../../../Pi/Test/harness-gui/Dumps'))
const out = join(here, 'public')
const esbuild = createRequire(join(here, '../gloom-app/package.json'))('esbuild')
const read = file => fs.readFileSync(file, 'utf8')
const clean = code => code.replace(/^\/\/# sourceMappingURL=.*$/gm, '')
const sha = data => createHash('sha256').update(data).digest('hex')
const save = (file, data) => {
  const target = join(out, file)
  fs.mkdirSync(dirname(target), { recursive: true })
  fs.writeFileSync(target, data)
}
const packages = join(source, 'packages')
const rows = [], scripts = []
const sorted = dir => fs.readdirSync(dir, { withFileTypes: true }).filter(d => d.isDirectory()).map(d => join(dir,d.name)).sort()
for (const group of sorted(packages)) for (const dir of sorted(group)) {
  if (!fs.existsSync(join(dir,'package.json'))) continue
  const pkg = JSON.parse(read(join(dir,'package.json')))
  const web = pkg.dumps?.client
  if (web?.platform !== 'web') continue
  const id = pkg.name
  if (!/^@dumps\/[\w-]+$/.test(id)) throw new Error('Unexpected module id ' + id)
  const input = join(dir, pkg.exports['./client'].default)
  const original = read(input)
  if (!original.includes('__ModuleLoader__.load({id:`' + id + '`')) throw new Error('Rebuild the browser bundle for ' + id)
  let browser = clean(original)
  if(id==='@dumps/dumps-client-ui-agent-preset')browser=adaptPresetBundle(browser)
  if (id === '@dumps/dumps-client-ui-settings-models') {
    // Natsum owns onboarding. Keep the complete original settings UI without registering its standalone welcome modal.
    const guard = 'if(!nativeShell)ctx.slots.inject(`settings.onboarding`'
    if (!browser.includes(guard)) throw Error('Review the upstream welcome mounting condition')
    browser = browser.replace(guard,'if(!nativeShell&&!window.NatsumDumps)ctx.slots.inject(`settings.onboarding`')
  }
  if (id === '@dumps/dumps-client-ui-workspace') {
    // Only explicit user navigation opens another conversation in the shared parent.
    // Cordis can retain background views for previews, so session/follow must never switch the parent.
    const open = 'openSession(target){this.replaceMain(target,this.lifetime.signal,`reveal`)}'
    if (!browser.includes(open)) throw Error('Review the upstream session navigation entry')
    browser = browser.replace(open,'openSession(target){if(window.NatsumDumps?.onOpen?.(target))return;this.replaceMain(target,this.lifetime.signal,`reveal`)}')
  }
  if (id === '@dumps/dumps-client-ui-permission-presets') {
    // Only the original acknowledged picker passes this marker. A typed slash command has no such confirmation.
    const command = 'const result=await live.command(`/permission ${preset}`)'
    if (!browser.includes(command)) throw Error('Review the upstream risk confirmation handler')
    browser = browser.replace(command,'window.NatsumDumps?.permissionPicker?.(sessionId,preset);'+command)
  }
  if (id === '@dumps/dumps-client-ui-renderer') {
    // Use the same renderer instance, contexts, registered slot components and styles. Its regular AppFrame mount is never called.
    const boundary='constructor(ctx){this.ctx=ctx}mount(container){if(this.disposed)'
    if(!browser.includes(boundary)) throw Error('Review the original UI renderer mount boundary')
    const extension=read(join(here,'slot-renderer.inc.js'))
    browser=browser.replace(boundary,'constructor(ctx){this.ctx=ctx}'+extension+'mount(container){if(this.disposed)')
  }
  if(id==='@dumps/dumps-experimental-client-ui-forge'){
    const original='address.slice(29).split(`/`)'
    // The prebuilt release inlined the old scheme length; the source derives it from its current prefix.
    if(!browser.includes(original))throw Error('Review the upstream Forge resource-address decoder')
    browser=browser.replace(original,'address.slice(PREFIX$1.length).split(`/`)')
  }
  if (id === '@dumps/dumps-client-ui-sidebar-right') {
    const original='tabInfoFactory=(standard,context)=>{const{sessionId}=standard;'
    if(!browser.includes(original))throw Error('Review the original sidebar tab information binding')
    browser=browser.replace(original,'tabInfoFactory=(standard,context)=>{if(context?.natsumTab)return context.natsumTab;const{sessionId}=standard;')
  }
  scripts.push(browser)
  const chunks = {}
  const copy = path => {
    const file = join(dir,'lib',path)
    const bytes = path.endsWith('.js') ? clean(read(file)) : fs.readFileSync(file)
    save('plugins/' + id + '/' + path, bytes)
    chunks[path] = sha(bytes)
  }
  for (const file of fs.readdirSync(join(dir,'lib')).sort()) {
    if (/^client\..+\.js$/.test(file) && !/^client\.(browser|node)\.js$/.test(file)) copy(file)
  }
  const assets = join(dir,'lib/assets')
  if (fs.existsSync(assets)) for (const file of fs.readdirSync(assets,{recursive:true}).sort()) {
    if (fs.lstatSync(join(assets,file)).isFile() && !file.endsWith('.map')) copy('assets/'+file)
  }
  const remoteReferences = new Set()
  const clientSrc = join(dir,'src/client')
  if (fs.existsSync(clientSrc)) for (const file of fs.readdirSync(clientSrc,{recursive:true})) {
    if (!/\.[jt]sx?$/.test(file) || /\.(spec|test)\./.test(file)) continue
    for (const match of read(join(clientSrc,file)).matchAll(/\bremote\.([a-zA-Z]\w*)\.([a-zA-Z]\w*)\s*\(/g))
      remoteReferences.add(match[1]+'/'+match[2])
  }
  rows.push({id,version:pkg.version,description:pkg.description,source:relative(source,input),remoteReferences:[...remoteReferences].sort(),
    sha256:sha(original),browserSha256:sha(browser),inject:web.inject||[],external:web.external||[],immediately:web.immediately===true,chunks})
}
const ids = rows.map(r=>r.id)
for (const row of rows) for (const dep of row.inject) if (!ids.includes(dep)) throw Error(row.id + ' requires ' + dep)
const rev = sha(JSON.stringify(rows))
const release = {version:rows.find(r=>r.id==='@dumps/dumps-client-modules').version,
  commit:execFileSync('git',['-C',source,'rev-parse','HEAD'], {encoding:'utf8'}).trim()}
const graph = {rev,release,entries:rows.map(({id,browserSha256:sha256,inject,external,immediately,version,description,remoteReferences})=>({
  version,description,remoteReferences,
  ...(id==='@dumps/dumps-client-ui-settings-models'?{config:{credentialOnboarding:false}}:{}),
  id,url:'plugins/??'+id+'/client.js&rev='+sha256,rev:sha256,inject,external,immediately
})), batches:[{phase:'bootstrap',url:'plugins.js',rev,entries:ids}]}
const template = read(join(packages,'client/modules/src/index.ts')).match(/const queue = `([\s\S]*?)`\s+const bootstrap = graph/)?.[1]
if (!template) throw new Error('Upstream client-modules bootstrap changed')
const moduleId = '@dumps/dumps-client-modules'
const queue = template.replaceAll('${bootstrapId}',JSON.stringify(moduleId)).replaceAll('${CLIENT_MODULES_ID}',moduleId)
save('bootstrap.js', queue+';\nwindow.__DUMPS_BOOT__='+JSON.stringify(graph)+';\n')
save('plugins.js',scripts.join('\n;\n'))
save('inventory.json',JSON.stringify({release,rev,entries:rows},null,2)+'\n')
save('LICENSE-Dumps.txt',read(join(source,'LICENSE')))
// Project the original serialized ui-chat schema onto the four fields implemented by the shared settings store.
const chatSource = join(packages,'client/ui-chat/src/chat-settings.ts')
const chat = await import(pathToFileURL(chatSource).href)
const z = (await import(pathToFileURL(createRequire(chatSource).resolve('@dumps/schemastery')).href)).default
const base = {
  transcriptView:chat.DEFAULT_TRANSCRIPT_VIEW_MODE,
  collapseTiming:chat.DEFAULT_COLLAPSE_TIMING,
  foldedReplies:chat.DEFAULT_FOLDED_REPLIES,
  performanceUsage:chat.DEFAULT_PERFORMANCE_USAGE
}
const fields = Object.fromEntries(Object.keys(base).map(key=>[key,key]))
const schema = z.object(Object.fromEntries(Object.keys(base).map(key=>[key,chat.ChatSettingsFields[key]]))).toJSON()
const config = {ns:chat.CHAT_SETTINGS_NAMESPACE,schema,base,fields}
fs.writeFileSync(join(here,'../gloom-app/packages/web/src/natsum-dumps-chat-schema.ts'),
  '// Generated by frontend/dumps-host/snapshot.mjs from Dumps ui-chat.\nexport const dumpsChat = '+JSON.stringify(config,null,2)+' as const;\n')
await esbuild.build({
  stdin:{contents:`
    import './base.css'
    export { Context } from '@dumps/cordis'
    export { getStaticModules } from './seed.ts'
    export { bootClient } from './boot-client.ts'
    export { STATE_LABELS } from './loader-status.ts'
    export { mountClient } from './mount.ts'
  `,resolveDir:join(packages,'client/web/src'),loader:'ts'},
  alias:{'@dumps/dumps-client-store':join(packages,'client/store/lib/index.js')},bundle:true,platform:'browser',format:'iife',globalName:'DumpsKernel',target:'es2022',minify:true,
  outfile:join(out,'kernel.js'),
  define:{'import.meta.url':'"about:blank"','process.versions.node':'"0.0.0"','process.execArgv':'[]','process.platform':'"browser"',
    'process.env.CORDIS_SHARED':'undefined','process.env.NODE_ENV':'"production"'},
  plugins:[{name:'upstream-browser',setup(build){
    // The YAML expression evaluator belongs to the server loader. In the browser reject expressions under strict CSP.
    build.onLoad({filter:/vendor\/loader\/src\/config\/utils\.ts$/},({path})=>{
      const source=read(path)
      const start=source.indexOf('export const evaluate = new Function')
      const end=source.indexOf('/** Recursively',start)
      if(start<0 || end<0) throw new Error('Unexpected Cordis loader configuration source')
      return {loader:'ts',contents:source.slice(0,start)+'export function evaluate(){ throw new Error("Natsum does not evaluate server configuration") }\n'+source.slice(end)}
    })
    build.onResolve({filter:/^node:module$/},()=>({path:join(source,'apps/web/src/node-module-stub.ts')}))
    build.onResolve({filter:/^node:/},args=>({path:args.path,namespace:'browser-absent'}))
    build.onLoad({filter:/.*/,namespace:'browser-absent'},()=>({contents:'export default {}'}))
  }}]
})
wrapSnapshot()
writeCarriers()
console.log(JSON.stringify({release,modules:rows.length,resources:rows.reduce((n,r)=>n+Object.keys(r.chunks).length,0),rev}))
