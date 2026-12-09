import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./gloom-platform-entry.ts',import.meta.url))],
 outfile:fileURLToPath(new URL('./src/upstream-platform.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],
 banner:{js:'import {createRequire as natsumCreateRequire} from "node:module";const require=natsumCreateRequire(import.meta.url);'},
 plugins:[{name:'owned-platform',setup(build){
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'unshared-keyring',namespace:'natsum-platform-credentials'}));
  build.onLoad({filter:/.*/,namespace:'natsum-platform-credentials'},()=>({contents:'export class Entry{constructor(){throw Error("Natsum platform does not access the upstream credential store")}}',loader:'js'}));
  build.onResolve({filter:/^@gloom\/services\/node$/},()=>({path:fileURLToPath(new URL('../../frontend/gloom-app/packages/services/src/paths.ts',import.meta.url))}));
  // Source/installed helpers use only this explicit, trusted OS-home projection.
  // getGloomDataRootDir still resolves GLOOM_DATA_BASE_DIR (Natsum-owned profile).
  build.onResolve({filter:/^node:os$/},args=>args.namespace==='natsum-platform-os'?{path:'node:os',external:true}:{path:'platform-os',namespace:'natsum-platform-os'});
  build.onLoad({filter:/.*/,namespace:'natsum-platform-os'},()=>({contents:'import * as native from "node:os";export * from "node:os";export const homedir=()=>process.env.NATSUM_SYSTEM_HOME || native.homedir();export default {...native,homedir};',loader:'js'}));
 }}]});
