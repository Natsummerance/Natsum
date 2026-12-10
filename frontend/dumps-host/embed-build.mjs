// Put the trusted, pinned upstream code in ordinary ES module closures. Nothing is installed on the host Window.
import fs from 'node:fs'
import {join,dirname} from 'node:path'
import {createHash} from 'node:crypto'
import {fileURLToPath} from 'node:url'
import {createRequire} from 'node:module'
const out=join(dirname(fileURLToPath(import.meta.url)),'public')
const globals='window,globalThis,self,document,location,history,navigator,localStorage,sessionStorage,fetch,WebSocket,Worker,XMLHttpRequest,EventSource,SharedWorker,WebTransport,BroadcastChannel,indexedDB,caches,parent,top,opener,open,addEventListener,removeEventListener,dispatchEvent,matchMedia,setTimeout,clearTimeout,setInterval,clearInterval,requestAnimationFrame,cancelAnimationFrame'
function closure(name,source,returns='') {
  return 'export function '+name+'(environment){\nconst {'+globals+'}=environment;\n'+source+'\n'+returns+'\n}\n'
}
function wrap(file,ret='') {
  const s=fs.readFileSync(file,'utf8')
  if(!s.startsWith('export function install(environment)'))fs.writeFileSync(file,closure('install',s,ret))
}
export function wrapSnapshot(){
  for(const file of ['bootstrap.js','plugins.js','kernel.js'])wrap(join(out,file),file==='kernel.js'?'return DumpsKernel;':'')
  for(const row of fs.readdirSync(join(out,'plugins'),{recursive:true})){
    if(typeof row==='string' && row.endsWith('.js'))wrap(join(out,'plugins',row))
  }
}
// Keep the original selector and its Natsum source adaptation in the shipped snapshot.
// Bug: copying source alone left Dumps' prebuilt blank-session guard active at runtime.
export function adaptPresetBundle(source) {
  const before='if(!session.blank||presetOf(session)===staged)'
  const after='if(presetOf(session)===staged)'
  if(source.includes(before))return source.replace(before,after)
  if(source.includes(after))return source
  throw Error('Review the upstream preset-selection guard before building Natsum')
}
export function writeCarriers(){
  const bundle=join(out,'plugins.js')
  fs.writeFileSync(bundle,adaptPresetBundle(fs.readFileSync(bundle,'utf8')))

  const esbuild=createRequire(join(out,'../../gloom-app/package.json'))('esbuild')
  const originalRpc=esbuild.buildSync({stdin:{contents:"import {createNativeDumpsTransport} from './native-remote.ts';window.NatsumNativeRemoteFactory=createNativeDumpsTransport;",resolveDir:dirname(fileURLToPath(import.meta.url)),loader:'ts'},bundle:true,platform:'browser',format:'iife',target:'es2022',write:false}).outputFiles[0].text
  const carriers=['local-media','models','terminal','forge','manager','transport']
  const scripts=[originalRpc,...carriers.map(name=>'(function(){\n'+fs.readFileSync(join(out,name+'.js'),'utf8')+'\n})();')].join('\n')
  fs.writeFileSync(join(out,'carriers.js'),closure('install',scripts))
  const inventoryFile=join(out,'inventory.json')
  const inventory=JSON.parse(fs.readFileSync(inventoryFile,'utf8'))
  const digest=file=>createHash('sha256').update(fs.readFileSync(join(out,file))).digest('hex')
  for(const row of inventory.entries)row.embeddedChunks=Object.fromEntries(Object.keys(row.chunks).filter(file=>file.endsWith('.js')).map(file=>[file,digest('plugins/'+row.id+'/'+file)]))
  inventory.runtimeFiles=Object.fromEntries(['environment.js','bootstrap.js','kernel.js','plugins.js','carriers.js','runtime.js'].map(file=>[file,digest(file)]))
  fs.writeFileSync(inventoryFile,JSON.stringify(inventory,null,2)+'\n')
}
if(process.argv[1]===fileURLToPath(import.meta.url))writeCarriers()
