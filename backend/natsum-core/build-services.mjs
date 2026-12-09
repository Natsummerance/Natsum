import {readFile} from "node:fs/promises";
import {createRequire} from "node:module";
import {fileURLToPath} from "node:url";
const require=createRequire(new URL("../../frontend/gloom-app/package.json",import.meta.url));
const options={bundle:true,platform:"node",format:"esm",target:"node24",external:["*.node"],
 banner:{js:'import {createRequire as natsumCreateRequire} from "node:module";const require=natsumCreateRequire(import.meta.url);'},
 plugins:[{name:"owned-profile",setup(build){
  build.onLoad({filter:/memoryService\.ts$/},async args=>({contents:(await readFile(args.path,"utf8")).replace('return join(homedir(), ".gloom", "cli", "memories", "projects");','return process.env.NATSUM_PROJECT_MEMORY_ROOT || join(homedir(), ".gloom", "cli", "memories", "projects");'),loader:"ts"}));
  build.onResolve({filter:/^@gloom\/services\/node$/},()=>({path:fileURLToPath(new URL("./gloom-scheduler-entry.ts",import.meta.url))}));
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:"unshared-keyring",namespace:"natsum-credentials"}));
  build.onLoad({filter:/.*/,namespace:"natsum-credentials"},()=>({contents:'export class Entry{constructor(){throw Error("Natsum does not access the upstream credential store")}}',loader:"js"}));
  build.onResolve({filter:/^node:os$/},args=>args.namespace==="natsum-owned"?{path:"node:os",external:true}:{path:"profile-os",namespace:"natsum-owned"});
  build.onLoad({filter:/.*/,namespace:"natsum-owned"},()=>({contents:'import * as native from "node:os";export * from "node:os";export const homedir=()=>process.env.NATSUM_AUX_ROOT;export default {...native,homedir};',loader:"js"}));
 }}]};
for(const [entry,out] of [["./gloom-services-entry.ts","upstream-services.mjs"],["../../frontend/gloom-app/packages/desktop/src/scheduler/index.ts","upstream-scheduler.mjs"]])
 await require("esbuild").build({...options,entryPoints:[fileURLToPath(new URL(entry,import.meta.url))],outfile:fileURLToPath(new URL("./src/"+out,import.meta.url))});

