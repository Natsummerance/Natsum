// Explicit future Electron renderer build. This script is not part of Swift's
// release pipeline and never downloads or packages an Electron runtime.
import {createRequire} from 'node:module';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {readFile} from 'node:fs/promises';
import {natsumOriginalDesktopPlatformPlugin} from './renderer-plugin.mjs';
const frontend=new URL('../../frontend/gloom-app/',import.meta.url);
const require=createRequire(new URL('package.json',frontend));
const vite=await import(pathToFileURL(require.resolve('vite')).href);
const root=fileURLToPath(new URL('packages/web/',frontend));
const choose=value=>typeof value==='string'?value:value&&choose(value.browser??value.import??value.default);
const workspaceSources={name:'natsum-original-renderer-workspaces',async resolveId(id){
 if(!id.startsWith('@gloom/'))return;
 const [name,...sub]=id.slice(7).split('/'),base=new URL('packages/'+name+'/',frontend);
 let pkg;try{pkg=JSON.parse(await readFile(new URL('package.json',base),'utf8'));}catch{return;}
 const key=sub.length?'./'+sub.join('/'):'.';let entry=choose(typeof pkg.exports==='string'?pkg.exports:pkg.exports?.[key]);
 if(!entry)for(const [pattern,value]of Object.entries(pkg.exports??{})){
  const [prefix,suffix]=pattern.split('*');if(suffix===undefined||!key.startsWith(prefix)||!key.endsWith(suffix))continue;
  const target=choose(value);if(target){entry=target.replaceAll('*',key.slice(prefix.length,suffix?-suffix.length:undefined));break;}
 }
 if(entry)return fileURLToPath(new URL(entry,base));
 }};
// The original HTML transform closes over this environment value when the
// config is loaded. Overriding define later does not enable its same-origin
// connect-src policy and would leave a rendered but disconnected product UI.
process.env.NATSUM_FILES_EMBEDDED='1';
const config=await vite.loadConfigFromFile({command:'build',mode:'production'},fileURLToPath(new URL('packages/web/vite.natsum.config.ts',frontend)),root);
if(!config)throw Error('Original Natsum renderer configuration not found');
await vite.build({...config.config,root,configFile:false,base:'./',plugins:[natsumOriginalDesktopPlatformPlugin(),workspaceSources,...(config.config.plugins??[])],
 define:{...config.config.define,'import.meta.env.VITE_NATSUM_FILES_ENABLED':'true'},
 build:{...config.config.build,outDir:fileURLToPath(new URL('./dist/renderer/',import.meta.url)),emptyOutDir:true}});
