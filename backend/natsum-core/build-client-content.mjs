import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {writeFile} from 'node:fs/promises';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
const ts=require('typescript'),contracts={clientConfig:['client-config/clientConfig.ts','IClientConfigService'],clientScenes:['client-scenes/clientScenes.ts','IClientScenesService'],marketingTouch:['marketing-touch/marketingTouch.ts','IMarketingTouchService'],cloudContent:['cloud-content/cloudContent.ts','ICloudContentService']};
const sources=Object.fromEntries(Object.entries(contracts).map(([key,[path]])=>[key,fileURLToPath(new URL('../../frontend/gloom-app/packages/services/src/'+path,import.meta.url))]));
const program=ts.createProgram(Object.values(sources),{target:ts.ScriptTarget.ESNext,module:ts.ModuleKind.ESNext,moduleResolution:ts.ModuleResolutionKind.Bundler,skipLibCheck:true,noEmit:true}),checker=program.getTypeChecker(),methods={};
for(const [key,[,name]] of Object.entries(contracts)){
 const file=program.getSourceFile(sources[key]),declaration=file?.statements.find(node=>ts.isInterfaceDeclaration(node)&&node.name.text===name);if(!declaration)throw Error('Original content contract not found: '+name);
 methods[key]=checker.getPropertiesOfType(checker.getTypeAtLocation(declaration)).map(symbol=>symbol.getName());
 if(methods[key].some(method=>/^on[A-Z]/.test(method)))throw Error('Review new original content event semantics before assembly');
}
await writeFile(new URL('./src/client-content-methods.mjs',import.meta.url),'// Generated from the original four IService contracts; no endpoint or business defaults.\nexport const clientContentMethods='+JSON.stringify(methods)+';\n');
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./client-content-entry.ts',import.meta.url))],
 outfile:fileURLToPath(new URL('./src/upstream-client-content.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],
 banner:{js:'import{createRequire as clientContentRequire}from"node:module";const require=clientContentRequire(import.meta.url);'},
 plugins:[{name:'no-keyring',setup(build){
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'not-used',namespace:'client-content'}));
  build.onLoad({filter:/.*/,namespace:'client-content'},()=>({contents:'export class Entry{constructor(){throw Error("Published client content does not access credentials")}}',loader:'js'}));
 }}]});
