// Original provisioning transactions/coordinator; explicit same-owner stores only.
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./provider-provisioning-entry.ts',import.meta.url))],
 outfile:fileURLToPath(new URL('./src/upstream-provisioning.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],
 banner:{js:'import{createRequire as natsumProvisioningRequire}from"node:module";const require=natsumProvisioningRequire(import.meta.url);'},
 plugins:[{name:'owned-provisioning-store',setup(build){
  // The exported executor receives its actual Source directly. Its sibling
  // FromWorkspace helper is not exported here; its unused Node barrel import
  // must not assemble another full local-service graph as a side effect.
  build.onResolve({filter:/^@gloom\/services\/node$/},args=>({path:args.path,external:true,sideEffects:false}));
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'unshared-keyring',namespace:'natsum-provisioning-keyring'}));
  build.onLoad({filter:/.*/,namespace:'natsum-provisioning-keyring'},()=>({contents:'export class Entry{constructor(){throw Error("Provisioning requires the injected Natsum-owned credential cipher")}}',loader:'js'}));
 }}],
});
