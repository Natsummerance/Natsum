// Read pinned Typert descriptors, including methods missed by lexical remote.foo.bar calls.
import {readdir,readFile,writeFile} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {join,relative} from 'node:path';
const root=fileURLToPath(new URL('../',import.meta.url));
const packages=join(root,'runtime/deps/dsh/node_modules/@deepseek-ai');
const inventory=JSON.parse(await readFile(join(root,'frontend/dumps-host/public/inventory.json'),'utf8'));
const references=new Map();
for(const plugin of inventory.entries)for(const action of plugin.remoteReferences){
 if(!references.has(action))references.set(action,[]);references.get(action).push(plugin.id);
}
const methods=new Map(),sources=[],errors=[];
function addInfo(info,path,bytes){
 if(!info?.spec?.methods)throw Error('Missing original Typert method descriptors');
 sources.push({package:info.spec.package,path:relative(root,path),sha256:createHash('sha256').update(bytes).digest('hex')});
 for(const [action,method]of Object.entries(info.spec.methods)){
  const row={package:info.spec.package,service:method.service,mode:method.mode??'unary',
   invocation:method.invocation,cancellation:method.cancellation??null,sourceLocation:method.sourceLocation,
   parameters:method.parameters.map(parameter=>({name:parameter.name,source:parameter.source,
    codec:parameter.codec?{mode:parameter.codec.mode,typeSymbol:parameter.codec.typeSymbol}:undefined,
    strictCodec:parameter.strictCodec?{mode:parameter.strictCodec.mode,typeSymbol:parameter.strictCodec.typeSymbol}:undefined})),
   result:method.result?{mode:method.result.mode,typeSymbol:method.result.typeSymbol}:null,uplink:method.uplink??null};
  if(!methods.has(action))methods.set(action,[]);methods.get(action).push(row);
 }
}
for(const name of (await readdir(packages)).filter(name=>name.startsWith('dsh-')).sort()){
 const path=join(packages,name,'lib/typert.remote-client.js');
 const bytes=await readFile(path).catch(error=>{if(error.code==='ENOENT')return null;throw error;});
 if(!bytes)continue;
 try{
  const info=(await import(pathToFileURL(path).href)).default;
  addInfo(info,path,bytes);
 }catch(error){errors.push({path:relative(root,path),message:error.message});}
}
for(const name of ['client-ui-sidechat','claude-code-mods','dumps-chat-import']){
 const path=join(root,'backend/natsum-dsh/full-host-plugins',name+'.mjs');
 const bytes=await readFile(path).catch(error=>{if(error.code==='ENOENT')return null;throw error;});if(!bytes)continue;
 try{addInfo((await import(pathToFileURL(path).href)).remoteContribution,path,bytes);}
 catch(error){errors.push({path:relative(root,path),message:error.message});}
}
const actions=Object.fromEntries([...methods].sort(([a],[b])=>a.localeCompare(b)).map(([action,descriptors])=>[action,{
 plugins:references.get(action)??[],declaredBeyondStaticReferences:!references.has(action),descriptors,
}]));
const missing=[...references.keys()].filter(action=>!methods.has(action)).sort();
const lexicalFalsePositives=[{action:'branches/filter',reason:'remote is a branch-group loop variable; branches.filter is Array.filter, not ctx.remote RPC',
 source:'runtime/deps/dsh/node_modules/@deepseek-ai/dsh-experimental-client-ui-forge/src/client/WorktreeToggle.tsx',line:151}];
const missingHostContributions=[
 {actions:['claudeCodeMods/pressBand','claudeCodeMods/watchBand'],package:'@deepseek-ai/dsh-experimental-claude-code-mods'},
 {actions:['sidechat/fork'],package:'@deepseek-ai/dsh-client-ui-sidechat'},
 {actions:['dumpsChatImport/limits'],package:'@deepseek-ai/dsh-dumps-chat-import'},
].filter(row=>row.actions.some(action=>missing.includes(action)));
const report={schemaVersion:1,sourceRelease:inventory.release,pluginCount:inventory.entries.length,staticReferenceCount:references.size,
 lexicalFalsePositives,reviewedStaticRemoteReferenceCount:references.size-lexicalFalsePositives.length,missingHostContributions,
 descriptorMethodCount:methods.size,declaredBeyondStaticReferences:[...methods.keys()].filter(action=>!references.has(action)).sort(),
 note:'Pinned original declaration coverage, not a claim of live Host registration. Dynamic runtime additions must dispatch through the original live Typert registry; no frontend method allowlist.',
 actions,staticReferencesWithoutInstalledDescriptor:missing,descriptorSources:sources,errors};
await writeFile(join(root,'docs/dumps-remote-contracts.json'),JSON.stringify(report,null,2)+'\n');
console.log(JSON.stringify({plugins:report.pluginCount,staticReferences:references.size,descriptors:methods.size,beyondStatic:report.declaredBeyondStaticReferences.length,missingStatic:missing,errors}));
