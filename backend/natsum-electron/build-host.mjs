// Compile the original pure Host factories; this does not fetch/launch Electron.
import {createRequire} from 'node:module';
import {readFile,mkdir,writeFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
const frontend=new URL('../../frontend/gloom-app/',import.meta.url),require=createRequire(new URL('package.json',frontend));
const metadata=JSON.parse(await readFile(new URL('package.json',frontend),'utf8'));
const ts=require('typescript'),accessor=fileURLToPath(new URL('packages/services/src/accessor.ts',frontend));
const program=ts.createProgram([accessor],{module:ts.ModuleKind.NodeNext,moduleResolution:ts.ModuleResolutionKind.NodeNext,strictNullChecks:true,skipLibCheck:true,noEmit:true}),checker=program.getTypeChecker();
const declaration=program.getSourceFile(accessor).statements.find(node=>ts.isInterfaceDeclaration(node)&&node.name.text==='IServiceAccessor');
const aliases={gloomAgentService:'agent',gloomTaskService:'tasks',gloomSessionService:'session',settingService:'settings'};
const catalog=declaration.members.map(member=>{
 const slot=member.name.getText(),type=checker.getNonNullableType(checker.getTypeAtLocation(member));
 return {slot,service:slot==='windowProjectDirectory'?null:aliases[slot]??slot.replace(/Service$/,''),descriptor:checker.typeToString(type),
  members:checker.getPropertiesOfType(type).map(property=>property.name)};
});
const choose=value=>typeof value==='string'?value:value&&choose(value.node??value.import??value.default);
await mkdir(new URL('./dist/',import.meta.url),{recursive:true});
await writeFile(new URL('./dist/service-catalog.json',import.meta.url),JSON.stringify(catalog,null,2)+'\n');
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('packages/web/src/natsum-model-service.ts',frontend))],outfile:fileURLToPath(new URL('./dist/natsum-model-service.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24'});
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./original-host-entry.ts',import.meta.url))],outfile:fileURLToPath(new URL('./dist/upstream-host.mjs',import.meta.url)),
 bundle:true,platform:'node',format:'esm',target:'node24',external:['electron','*.node'],nodePaths:[fileURLToPath(new URL('node_modules',frontend))],
 banner:{js:'import {createRequire as natsumElectronHostRequire} from "node:module";const require=natsumElectronHostRequire(new URL("../../../frontend/gloom-app/package.json",import.meta.url));'},
 define:{__GLOOM_VERSION__:JSON.stringify(metadata.version),__GLOOM_MIN_COMPATIBLE_VERSION__:JSON.stringify(metadata.gloomCompatibility?.minCompatibleVersion??metadata.version)},
 plugins:[{name:'natsum-original-host',setup(build){
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},args=>({path:args.path,external:true}));
  build.onResolve({filter:/^@gloom\//},async args=>{
   const [name,...sub]=args.path.slice(7).split('/'),base=new URL('packages/'+name+'/',frontend);
   const pkg=JSON.parse(await readFile(new URL('package.json',base),'utf8'));
   const exported=pkg.exports?.[sub.length?'./'+sub.join('/'):'.'];
   const entry=choose(exported)??(!sub.length?pkg.module??pkg.main:undefined);
   if(!entry)throw Error('Original Host source export unavailable: '+args.path);
   return {path:fileURLToPath(new URL(entry,base))};
  });
 }}]});
