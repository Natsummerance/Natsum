import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./gloom-window-controller-entry.ts',import.meta.url))],
 outfile:fileURLToPath(new URL('./src/upstream-window-controller.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],
 banner:{js:'import {createRequire as natsumCreateRequire} from "node:module";const require=natsumCreateRequire(import.meta.url);'},
 plugins:[{name:'owned-window-controller',setup(build){
  build.onLoad({filter:/gloomTaskServiceAdapter\.ts$/},async args=>({contents:(await readFile(args.path,'utf8'))+'\nexport {mapMessage as mapOriginalTaskMessage,contextUsageFromProjection,sessionTodosToPlanSteps,sessionGoalStatsToRuntime,sessionTodoGroupsToRuntime,pendingPermissionToStreamEvent};\n',loader:'ts'}));
  build.onResolve({filter:/^@gloom\/(rpc|services)$/},args=>({path:fileURLToPath(new URL('../../frontend/gloom-app/packages/'+args.path.slice(7)+'/src/index.ts',import.meta.url))}));
  build.onResolve({filter:/^@gloom\/services\/node$/},()=>({path:fileURLToPath(new URL('../../frontend/gloom-app/packages/services/src/logger/serviceLogger.ts',import.meta.url))}));
  build.onResolve({filter:/^\.\/natsum-chat\.js$/},()=>({path:'explicit-scope-transport',namespace:'natsum-controller-http'}));
  build.onLoad({filter:/.*/,namespace:'natsum-controller-http'},()=>({contents:'export function requestLocal(){throw Error("Node Controller requires its captured account/workspace transport")}',loader:'js'}));
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'no-upstream-keyring',namespace:'natsum-controller-credentials'}));
  build.onLoad({filter:/.*/,namespace:'natsum-controller-credentials'},()=>({contents:'export class Entry{constructor(){throw Error("Natsum Controller does not access the upstream credential store")}}',loader:'js'}));
 }}]});
// Link the real consumer so missing protocol exports fail this build before packaging.
await import("./src/native-projection.mjs");
