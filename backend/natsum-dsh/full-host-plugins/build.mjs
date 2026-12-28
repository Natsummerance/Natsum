// Compile vendored editable factories, keeping the one installed DSH/Cordis runtime.
import {createRequire} from 'node:module';
import {readFile,writeFile,stat} from 'node:fs/promises';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {dirname,join,relative} from 'node:path';
import {createHash} from 'node:crypto';
const here=dirname(fileURLToPath(import.meta.url)),root=fileURLToPath(new URL('../../../',import.meta.url));
const esbuild=createRequire(join(root,'frontend/gloom-app/package.json'))('esbuild');
const sdk=createRequire(join(root,'runtime/deps/dsh/package.json'));
const source=JSON.parse(await readFile(join(here,'SOURCE.json'),'utf8'));
// esbuild cannot inline an imported TypeScript const enum from an external
// package. Read the actual pinned declaration rather than inventing runtime exports.
const fiberSource=await readFile(join(root,'runtime/deps/dsh/node_modules/@deepseek-ai/cordis/src/fiber.ts'),'utf8');
const fiberEnum=fiberSource.match(/export const enum FiberState\s*\{([^}]+)\}/)?.[1];
if(!fiberEnum)throw Error('Review the installed Cordis FiberState declaration');
const fiberValues={};let ordinal=0;
for(const raw of fiberEnum.split(',').map(value=>value.trim()).filter(Boolean)){
 const item=/^([A-Z_]+)(?:\s*=\s*(\d+))?$/.exec(raw);if(!item)throw Error('Review Cordis enum expression: '+raw);
 if(item[2]!==undefined)ordinal=Number(item[2]);fiberValues[item[1]]=ordinal++;
}
for(const row of source.files){
 const hash=createHash('sha256').update(await readFile(join(here,row.path))).digest('hex');
 if(hash!==row.sha256)throw Error('Review and record the vendored source change before building: '+row.path);
}
const built=[];
for(const name of ['client-ui-sidechat','claude-code-mods','dumps-chat-import']){
 const outfile=join(here,name+'.mjs'),dependencies=new Map();
 const result=await esbuild.build({
  stdin:{contents:`import Original from './${name}/src/index.ts';import remoteContribution from './${name}/metadata/remote.js';
export const name=${JSON.stringify('natsum-original-'+name)};
export const inject=[...(Original.inject??[]),'typert'];export const Config=Original.Config;
export {Original,remoteContribution};
export function apply(ctx,config){ctx.typert.remotes.register(remoteContribution);ctx.plugin(Original,config);}
`,resolveDir:here,loader:'ts'},
  outfile,bundle:true,platform:'node',format:'esm',target:'node24',write:false,
  banner:{js:'// Generated only from vendored source by full-host-plugins/build.mjs. See SOURCE.json and LICENSE.upstream.'},
  plugins:[{name:'same-native-runtime',setup(build){
   build.onResolve({filter:/^natsum:cordis-runtime$/},()=>{
    let path=relative(here,sdk.resolve('@deepseek-ai/cordis')).split('\\').join('/');if(!path.startsWith('.'))path='./'+path;
    return {path,external:true};
   });
   build.onLoad({filter:/.*/,namespace:'cordis-const-enum'},()=>({contents:'export * from "natsum:cordis-runtime";export const FiberState=Object.freeze('+JSON.stringify(fiberValues)+');',loader:'js'}));
   build.onResolve({filter:/^(?:@dumps\/|zod$|fflate$)/},async args=>{
    const mapped=args.path.startsWith('@dumps/dumps-')?args.path.replace('@dumps/dumps-','@deepseek-ai/dsh-'):args.path.startsWith('@dumps/')?args.path.replace('@dumps/','@deepseek-ai/'):args.path;
    let resolved=sdk.resolve(mapped);
    // Use the same ESM Zod instance that the installed DSH registry imports.
    if(mapped==='zod'&&resolved.endsWith('.cjs')){const candidate=resolved.slice(0,-4)+'.js';if(await stat(candidate).catch(()=>null))resolved=candidate;}
    dependencies.set(args.path,{mapped,path:relative(root,resolved)});
    if(args.path==='@dumps/cordis')return {path:args.path,namespace:'cordis-const-enum'};
    let path=relative(here,resolved).split('\\').join('/');if(!path.startsWith('.'))path='./'+path;
    return {path,external:true};
   });
  }}],
 });
 const output=result.outputFiles[0].text;await writeFile(outfile,output);
 built.push({name,path:relative(root,outfile),sha256:createHash('sha256').update(output).digest('hex'),dependencies:Object.fromEntries([...dependencies].sort(([a],[b])=>a<b?-1:a>b?1:0))});
}
await writeFile(join(here,'BUILD.json'),JSON.stringify({sourceCommit:source.commit,sourceVersion:source.version,
 compilerAdaptations:[{kind:'external-ts-const-enum',source:'runtime/deps/dsh/node_modules/@deepseek-ai/cordis/src/fiber.ts',sha256:createHash('sha256').update(fiberSource).digest('hex'),values:fiberValues}],built},null,2)+'\n');
console.log(JSON.stringify({factories:built.map(row=>row.name),sourceFiles:source.files.length}));
