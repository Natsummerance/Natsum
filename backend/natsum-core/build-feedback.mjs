import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./feedback-entry.ts',import.meta.url))],
 outfile:fileURLToPath(new URL('./src/upstream-feedback.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],
 define:{__GLOOM_VERSION__:'natsumFeedbackAppVersion',__GLOOM_COMMIT__:'natsumFeedbackAppCommit',__GLOOM_BUILD_TIME__:'natsumFeedbackBuildTime'},
 banner:{js:'import{createRequire as feedbackRequire}from"node:module";const require=feedbackRequire(import.meta.url);const natsumFeedbackAppVersion=process.env.NATSUM_APP_VERSION||"unknown",natsumFeedbackAppCommit=process.env.NATSUM_APP_COMMIT||"unknown",natsumFeedbackBuildTime=process.env.NATSUM_APP_BUILD_TIME||"unknown";'},
 plugins:[{name:'feedback-owned-storage',setup(build){
  build.onResolve({filter:/^node:os$/},args=>args.namespace==='feedback-owned-os'?{path:'node:os',external:true}:{path:'owned-os',namespace:'feedback-owned-os'});
  build.onLoad({filter:/.*/,namespace:'feedback-owned-os'},()=>({contents:'import*as native from"node:os";export*from"node:os";export const homedir=()=>{if(!process.env.NATSUM_AUX_ROOT)throw Error("Feedback diagnostic profile is unavailable");return process.env.NATSUM_AUX_ROOT;};export default{...native,homedir};',loader:'js'}));
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'not-used',namespace:'feedback'}));
  build.onLoad({filter:/.*/,namespace:'feedback'},()=>({contents:'export class Entry{constructor(){throw Error("Feedback uses its injected Natsum credential owner")}}',loader:'js'}));
 }}]});
