import {createRequire} from 'node:module';
import {readFile,mkdir,writeFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
const frontend=new URL('../../frontend/gloom-app/',import.meta.url);
const require=createRequire(new URL('package.json',frontend));
const metadata=JSON.parse(await readFile(new URL('package.json',frontend),'utf8'));
const sharedMetadata=JSON.parse(await readFile(new URL('packages/shared/package.json',frontend),'utf8'));
const options={bundle:true,platform:'node',format:'esm',target:'node24',nodePaths:[fileURLToPath(new URL('node_modules',frontend))],external:['*.node'],
 define:{__GLOOM_VERSION__:JSON.stringify(metadata.version),__GLOOM_MIN_COMPATIBLE_VERSION__:JSON.stringify(metadata.gloomCompatibility?.minCompatibleVersion??metadata.version)},
 banner:{js:'import {createRequire as natsumSourceCliRequire} from "node:module";const require=natsumSourceCliRequire(import.meta.url);'},
 plugins:[{name:'natsum-source-cli',setup(build){
  build.onResolve({filter:/^@gloom\/services\/node$/},()=>({path:fileURLToPath(new URL('./cli-node-entry.ts',import.meta.url))}));
  build.onResolve({filter:/^\.\/http\.js$/},args=>args.importer.endsWith('/server-core/core.ts')?{path:fileURLToPath(new URL('./core-adapter.mjs',import.meta.url))}:undefined);
  build.onResolve({filter:/^@gloom\/(rpc|services|shared)$/},args=>({path:fileURLToPath(new URL('packages/'+args.path.slice(7)+'/src/index.ts',frontend))}));
  build.onResolve({filter:/^@gloom\/shared\//},args=>{
   const entry=sharedMetadata.exports['./'+args.path.slice(14)];
   if(typeof entry!=='string')throw Error('Unknown original shared entry '+args.path);
   return {path:fileURLToPath(new URL('packages/shared/'+entry,frontend))};
  });
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'owned-source-keyring',namespace:'natsum-source-cli'}));
  build.onLoad({filter:/.*/,namespace:'natsum-source-cli'},()=>({contents:'export class Entry{constructor(){throw Error("Natsum Source Server credentials belong to the existing Natsum owner")}}',loader:'js'}));
  // Keep the original Supervisor/OS manager. Namespace its owned root so it
  // cannot adopt a user's independent Gloom installation.
  build.onLoad({filter:/vendor\/gloom-server-cli\/src\/runtime\/paths\.ts$/},async args=>({contents:(await readFile(args.path,'utf8')).replace('return join(configured || homedir(), ".gloom", "server");','return join(configured || homedir(), ".natsum", "server");'),loader:'ts'}));
  // The original three-entry stdio placed IPC on fd 2. Any native diagnostic
  // then corrupted the JSON IPC stream. Keep stderr separate from real IPC.
  build.onLoad({filter:/vendor\/gloom-server-cli\/src\/cli\.ts$/},async args=>({contents:(await readFile(args.path,'utf8')).replace('stdio: ["ignore", "ignore", "ipc"],','stdio: ["ignore", "ignore", "inherit", "ipc"],'),loader:'ts'}));
  build.onLoad({filter:/vendor\/gloom-server-cli\/src\/server-core\/core\.ts$/},async args=>{
   let text=await readFile(args.path,'utf8');
   text=text.replace(/  const credentialsFile = await resolveServerCredentialFile\([\s\S]*?  const sourceServerId = \(await resolveCoreServerId\(\)\) \?\? hostname\(\) \?\? "gloom-server";/,
    '  const topicResourcePeers = undefined;\n  const gloomBuiltinProviderConfigFilePath = undefined;\n  const sourceServerId = (await resolveCoreServerId()) ?? hostname() ?? "natsum-source-server";');
   text=text.replace(/  const legacyUpdateOwner =[\s\S]*?    : undefined;/,'  const credentialCipherProvider = undefined;');
   // Remove imports whose owners were explicitly replaced above. No placeholder
   // provider config, credential cipher or original Gloom cloud graph starts.
   text=text.replace(/  materializeGloomBuiltinProviderConfig,\n|  getAppConfigDir,\n|  getCredentialsFilePath,\n|  GLOOM_BUILTIN_PROVIDER_CONFIG_FILE_ENV,\n|  createTopicResourcePeers,\n/g,'');
   return {contents:text,loader:'ts'};
  });
 }}]};
await mkdir(new URL('./dist/',import.meta.url),{recursive:true});
await writeFile(new URL('./dist/package.json',import.meta.url),JSON.stringify({type:'module'})+'\n');
await require('esbuild').build({...options,entryPoints:[fileURLToPath(new URL('./vendor/gloom-server-cli/src/main.ts',import.meta.url))],outfile:fileURLToPath(new URL('./dist/server-cli.js',import.meta.url))});
await require('esbuild').build({...options,entryPoints:[fileURLToPath(new URL('./vendor/gloom-server-cli/src/server-core/entry.ts',import.meta.url))],outfile:fileURLToPath(new URL('./dist/server-core.js',import.meta.url))});
