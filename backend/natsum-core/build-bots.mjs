// Reuse the complete original Bot service; no channels, accounts or models are opened at build time.
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./gloom-bots-entry.ts',import.meta.url))],
 outfile:fileURLToPath(new URL('./src/upstream-bots.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],
 banner:{js:'import{createRequire as natsumBotRequire}from"node:module";const require=natsumBotRequire(import.meta.url);'},
 plugins:[{name:'owned-bot-storage',setup(build){
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'unshared-keyring',namespace:'natsum-bots-keyring'}));
  build.onLoad({filter:/.*/,namespace:'natsum-bots-keyring'},()=>({contents:'export class Entry{constructor(){throw Error("Bots use the injected Natsum credential owner")}}',loader:'js'}));
 }}],
});
