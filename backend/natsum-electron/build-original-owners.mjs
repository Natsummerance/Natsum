// Compile the unchanged original preload, ExtensionHost and Main owners only.
// No Electron executable is installed, started, copied or packaged by this file.
import {createRequire} from 'node:module';
import {readFile,mkdir,writeFile,access} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import {resolve,relative,sep} from 'node:path';
const frontend=new URL('../../frontend/gloom-app/',import.meta.url),require=createRequire(new URL('package.json',frontend));
const sourceRoot=fileURLToPath(new URL('../../',import.meta.url));
const metadata=JSON.parse(await readFile(new URL('package.json',frontend),'utf8'));
const choose=value=>typeof value==='string'?value:value&&choose(value.node??value.import??value.default);
const options={absWorkingDir:sourceRoot,bundle:true,platform:'node',target:'node24',packages:'external',external:['electron','*.node'],nodePaths:[fileURLToPath(new URL('node_modules',frontend))],metafile:true,logLevel:'silent',
 define:{__GLOOM_VERSION__:JSON.stringify(metadata.version),__GLOOM_MIN_COMPATIBLE_VERSION__:JSON.stringify(metadata.gloomCompatibility?.minCompatibleVersion??metadata.version),
  __GLOOM_ARMS_RUM_ENDPOINT__:'""',__GLOOM_TELEMETRY_REPORT_ENDPOINT__:'""',__GLOOM_AUTO_UPDATE_ENABLED__:'false'},
 plugins:[{name:'natsum-original-electron-sources',setup(build){
  build.onLoad({filter:/desktop[\\/]src[\\/]preload[\\/]index\.ts$/},async args=>({contents:(await readFile(args.path,'utf8'))+`
contextBridge.exposeInMainWorld('__NATSUM_MAC_DESKTOP__',process.platform === 'darwin');
contextBridge.exposeInMainWorld('__NATSUM_DESKTOP_PLATFORM__',process.platform);
if(process.platform === 'win32') contextBridge.exposeInMainWorld('__NATSUM_STORAGE__',
 (op:string,key?:string)=>ipcRenderer.invoke('natsum:storage',op,key));
`,loader:'ts'}));
  build.onResolve({filter:/^@gloom\//},async args=>{
   const [name,...sub]=args.path.slice(7).split('/'),base=new URL('packages/'+name+'/',frontend),pkg=JSON.parse(await readFile(new URL('package.json',base),'utf8'));
   const key=sub.length?'./'+sub.join('/'):'.';let entry=choose(typeof pkg.exports==='string'?pkg.exports:pkg.exports?.[key]);
   if(!entry)for(const [pattern,value]of Object.entries(pkg.exports??{})){
    const [prefix,suffix]=pattern.split('*');if(suffix===undefined||!key.startsWith(prefix)||!key.endsWith(suffix))continue;
    const target=choose(value);if(target){entry=target.replaceAll('*',key.slice(prefix.length,suffix?-suffix.length:undefined));break;}
   }
   entry??=!sub.length?pkg.module??pkg.main:undefined;
   if(!entry)throw Error('Original Electron workspace export unavailable: '+args.path);
   let path=fileURLToPath(new URL(entry,base));
   if(path.endsWith('.js'))try{await access(path);}catch{for(const extension of ['.ts','.tsx']){const candidate=path.slice(0,-3)+extension;try{await access(candidate);path=candidate;break;}catch{}}}
   return {path};
  });
 }}]};
export const originalElectronSourceBuildOptions=options;
const entries=[
 ['preload/index.cjs','packages/desktop/src/preload/index.ts','cjs'],
 ['preload/pluginSandbox.cjs','packages/desktop/src/preload/pluginSandbox/index.ts','cjs'],
 ['extension-host/index.js','packages/desktop/src/extension-host/index.ts','esm'],
 ['main/original-owners.mjs',null,'esm'],
];
const dependencies=new Set(),sandboxOutputs=[],sourceInputs=new Set();
function recordInputs(result){for(const name of Object.keys(result.metafile.inputs)){
 const path=relative(sourceRoot,resolve(sourceRoot,name)).split(sep).join('/');
 if((path.startsWith('frontend/gloom-app/packages/')&&!path.includes('/node_modules/'))||path.startsWith('backend/natsum-electron/'))sourceInputs.add(path);
}}
for(const [output,input,format]of entries){
 const outfile=new URL('./dist/'+output,import.meta.url);await mkdir(new URL('.',outfile),{recursive:true});
 // Electron sandbox preload 的 require 仅允许内建白名单；普通 npm 依赖必须内联。
 // ExtensionHost 沿用原 tsup 的 SDK 内联边界，避免 UtilityProcess 丢失查找路径。
 const isolated=format==='cjs'||output.startsWith('extension-host/');
 const result=await require('esbuild').build({...options,format,packages:isolated?undefined:'external',
  ...(format==='esm'?{banner:{js:"import {createRequire as natsumElectronRequire} from 'node:module';const require=natsumElectronRequire(new URL('../../../../frontend/gloom-app/package.json',import.meta.url));"}}:{}),
  entryPoints:[fileURLToPath(input?new URL(input,frontend):new URL('./original-main-owners-entry.ts',import.meta.url))],outfile:fileURLToPath(outfile)});
 for(const value of Object.values(result.metafile.outputs))for(const item of value.imports)if(item.external)dependencies.add(item.path);
 recordInputs(result);
}
// 原 sandbox shell/alias 同样从其 TS 入口编译；不借用用户安装目录的旧产物。
for(const [output,input,format]of [
 ['sandbox-renderer/assets/shell.js','packages/desktop/src/renderer/src/plugin-sandbox/main.ts','esm'],
 ['plugin-sandbox/plugin-sandbox-alias.js','packages/desktop/src/renderer/src/plugin-sandbox/alias.ts','iife'],
 ['plugin-sandbox/gen-ui.js','packages/desktop/src/renderer/src/plugin-sandbox/genUi.ts','iife'],
]){
 const outfile=new URL('./dist/'+output,import.meta.url);await mkdir(new URL('.',outfile),{recursive:true});
 const result=await require('esbuild').build({...options,platform:'browser',target:'chrome144',packages:undefined,format,
  entryPoints:[fileURLToPath(new URL(input,frontend))],outfile:fileURLToPath(outfile)});
 recordInputs(result);
 sandboxOutputs.push(output);
}
const shell=await readFile(new URL('packages/desktop/src/renderer/plugin-sandbox.html',frontend),'utf8');
if(!shell.includes('./src/plugin-sandbox/main.ts'))throw Error('Original sandbox shell build marker changed');
await writeFile(new URL('./dist/sandbox-renderer/plugin-sandbox.html',import.meta.url),shell.replace('./src/plugin-sandbox/main.ts','./assets/shell.js'));
sandboxOutputs.push('sandbox-renderer/plugin-sandbox.html');
const {copyGenUiRuntimeAssets}=await import('../../frontend/gloom-app/packages/desktop/scripts/gen-ui-runtime-assets.mjs');
await copyGenUiRuntimeAssets(fileURLToPath(new URL('./dist/plugin-sandbox/',import.meta.url)));
sourceInputs.add('frontend/gloom-app/packages/desktop/src/renderer/plugin-sandbox.html');
const sourceSha256=Object.fromEntries(await Promise.all([...sourceInputs].sort().map(async path=>[path,createHash('sha256').update(await readFile(resolve(sourceRoot,path))).digest('hex')])));
await writeFile(new URL('./dist/original-owners.json',import.meta.url),JSON.stringify({source:'frontend/gloom-app/packages/desktop/src',electronVersion:'44.7.0',
 outputs:[...entries.map(([output])=>output),...sandboxOutputs],runtimeDependencies:[...dependencies].sort(),sourceSha256,runtimeInstalledByBuild:false,mainBootstrapConnected:false,
 boundary:'Original owners compiled from source; actual Main/Host wiring and runtime validation remain separate. No whole original cloud graph is started.'},null,2)+'\n');
