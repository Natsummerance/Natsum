// Build the original Main and original Window Host with only the documented
// owner/transport composition seams changed. Does not launch or install an app.
import {createRequire} from 'node:module';
import {readFile,mkdir,writeFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import {relative,resolve} from 'node:path';
import {transformOriginalElectronSource} from './source-policy.mjs';
await import('./build-host.mjs');
const {originalElectronSourceBuildOptions:base}=await import('./build-original-owners.mjs');
const frontend=new URL('../../frontend/gloom-app/',import.meta.url),require=createRequire(new URL('package.json',frontend));
const ts=require('typescript');
const plugin={name:'natsum-original-main-host-owners',setup(build){
 build.onResolve({filter:/^natsum-electron-original-runtime-ports$/},()=>({path:'../../original-runtime-ports.mjs',external:true}));
 build.onLoad({filter:/desktop[\\/]src[\\/](main|host|preinstalled-tools)[\\/].*\.ts$/},async args=>({contents:transformOriginalElectronSource(ts,await readFile(args.path,'utf8'),args.path),loader:'ts'}));
 }};
await mkdir(new URL('./dist/',import.meta.url),{recursive:true});
await writeFile(new URL('./dist/package.json',import.meta.url),JSON.stringify({name:'natsum-original-electron-runtime',private:true,type:'module'})+'\n');
const outputs=[],sourceInputs=new Set();
for(const [name,input]of [['main/index','main/index'],['host/index','host/index'],['preinstalled-tools/process','preinstalled-tools/process']]){
 const isChild=!name.startsWith('main/');
 const outfile=new URL('./dist/'+name+(isChild?'.original.js':'.js'),import.meta.url);await mkdir(new URL('.',outfile),{recursive:true});
 const result=await require('esbuild').build({...base,define:{...base.define,__GLOOM_PREINSTALL_TEST_BUILD__:'false'},format:'esm',plugins:[plugin,...base.plugins],
  banner:{js:"import {createRequire as natsumOriginalMainRequire} from 'node:module';const require=natsumOriginalMainRequire(new URL('../../../../frontend/gloom-app/package.json',import.meta.url));"},
  entryPoints:[fileURLToPath(new URL('packages/desktop/src/'+input+'.ts',frontend))],outfile:fileURLToPath(outfile)});
 outputs.push({file:name+'.js',runtimeDependencies:[...new Set(Object.values(result.metafile.outputs).flatMap(value=>value.imports.filter(row=>row.external).map(row=>row.path)))].sort()});
 for(const path of Object.keys(result.metafile.inputs))if(!path.includes('/node_modules/'))sourceInputs.add(relative(base.absWorkingDir,resolve(base.absWorkingDir,path)).replaceAll('\\','/'));
 if(isChild)await writeFile(new URL('./dist/'+name+'.js',import.meta.url),"import {installSourceDependencyResolution} from '../../dependency-resolution.mjs';installSourceDependencyResolution();await import('./"+name.split('/').at(-1)+".original.js');\n");
}
const sourceSha256=Object.fromEntries(await Promise.all([...sourceInputs].sort().map(async path=>[path,createHash('sha256').update(await readFile(resolve(base.absWorkingDir,path))).digest('hex')])));
await writeFile(new URL('./dist/bootstrap-build.json',import.meta.url),JSON.stringify({originalMainHostCompiled:true,productBootstrapRuntimeVerified:false,outputs,sourceSha256,
 sourcePolicy:'backend/natsum-electron/source-policy.mjs',singleCanonicalNativeOwner:true,originalCloudGraphEnabled:false},null,2)+'\n');
