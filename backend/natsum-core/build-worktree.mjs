import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./gloom-worktree-entry.ts',import.meta.url))],
 outfile:fileURLToPath(new URL('./src/upstream-worktree.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],
 banner:{js:'import {createRequire as natsumCreateRequire} from "node:module";const require=natsumCreateRequire(import.meta.url);'},
 plugins:[{name:'owned-worktree',setup(build){
  build.onResolve({filter:/^@gloom\/services\/node$/},()=>({path:fileURLToPath(new URL('../../frontend/gloom-app/packages/services/src/logger/serviceLogger.ts',import.meta.url))}));
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'no-upstream-keyring',namespace:'natsum-worktree-credentials'}));
  build.onLoad({filter:/.*/,namespace:'natsum-worktree-credentials'},()=>({contents:'export class Entry{constructor(){throw Error("Natsum Worktree does not access the upstream credential store")}}',loader:'js'}));
 }}]});
