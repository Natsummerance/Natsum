import {readFile,writeFile} from "node:fs/promises";
import {createHash} from 'node:crypto';
import {createRequire} from "node:module";
import {fileURLToPath} from "node:url";
const require=createRequire(new URL("../../frontend/gloom-app/package.json",import.meta.url));
const options={bundle:true,platform:"node",format:"esm",target:"node24",external:["*.node"],
 banner:{js:'import {createRequire as natsumCreateRequire} from "node:module";const require=natsumCreateRequire(import.meta.url);'},
 plugins:[{name:"owned-profile",setup(build){
  // Keep the original Gloom hook service for user settings and old .gloom
  // projects. The second factory must inspect the exact paths whose digests
  // the original ZCode host authorizes. It never writes user/trust settings.
  build.onResolve({filter:/^natsum:hook-(service|discovery)$/},({path})=>({
   path:fileURLToPath(new URL('../../frontend/gloom-app/packages/'+(path.endsWith('service')?
    'services/src/hooks/hooksService.ts':'shared/src/workspace-hook-config.ts'),import.meta.url)),suffix:'?zcode-hooks'}));
  build.onLoad({filter:/(hooksService|workspace-hook-config)\.ts$/},async args=>{
   if(args.suffix!=='?zcode-hooks')return;
   const original=await readFile(args.path,'utf8');
   let contents=original.replaceAll('.gloom','.zcode').replaceAll('gloom.json','zcode.json');
   if(args.path.endsWith('hooksService.ts')){
    contents='import {readWorkspaceHookProjectSources, createWorkspaceHookSourceInput} from "natsum:hook-discovery";\n'+
      contents.replace('  readWorkspaceHookProjectSources,','').replace('  createWorkspaceHookSourceInput,','')
        .replace('return envHome && envHome.length > 0 ? envHome : homedir();',
          'return resolve(process.env.NATSUM_AUX_ROOT!, "..", "kernel-homes", "zcode");')
        .replace('await writeGloomHooksConfig(undefined, userHooks);','');
    if(!contents.includes('kernel-homes')||contents.includes('writeGloomHooksConfig(undefined,'))throw Error('Unrecognized Hook factory');
   }
   return {contents,loader:'ts'};
  });
  build.onLoad({filter:/desktop[\\/]src[\\/]scheduler[\\/]index\.ts$/},async args=>({contents:(await readFile(args.path,'utf8'))+'\nexport {offPeakRepo as natsumHostOffPeakRepo};\n',loader:'ts'}));
  build.onLoad({filter:/project[\\/]data[\\/]project-data\.ts$/},async args=>({contents:(await readFile(args.path,'utf8'))+'\nexport {deletableDirectories};\n',loader:'ts'}));
  build.onLoad({filter:/gloomAgentService\.ts$/},async args=>{
   const source=await readFile(args.path,'utf8'),ts=require('typescript');
   const file=ts.createSourceFile(args.path,source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TS),edits=[];
   const factory=file.statements.find(node=>ts.isFunctionDeclaration(node)&&node.name?.text==='createGloomAgentService');
   const returned=factory.body.statements.find(ts.isReturnStatement).expression.getText(file);let implementation;
   function findImplementation(node){if(ts.isVariableDeclaration(node)&&node.name.getText(file)===returned)implementation=node.initializer;ts.forEachChild(node,findImplementation);}findImplementation(factory);
   const methods=implementation.properties.map(node=>node.name.getText(file)).filter(name=>name!=='disposeAllAndWait');
   await writeFile(new URL('./src/native-agent-methods.json',import.meta.url),JSON.stringify({source:'frontend/gloom-app/packages/services/src/gloom-agent/gloomAgentService.ts',sha256:createHash('sha256').update(source).digest('hex'),methods},null,2)+'\n');
   let creationClientPorts=0;
   function visit(node){if(ts.isMethodDeclaration(node)&&node.name.getText(file)==='createSession'){
    function sessionClient(child){if(ts.isCallExpression(child)&&child.expression.getText(file)==='getClient'){
     edits.push([child.getStart(file),child.end,'options.__natsumReadOnlySessionClient(params,()=>getReadOnlyClient(params))']);creationClientPorts++;
    }ts.forEachChild(child,sessionClient);}sessionClient(node.body);
   }
   if(ts.isVariableDeclaration(node)&&node.initializer&&ts.isNewExpression(node.initializer)&&node.initializer.expression.getText(file)==='GloomAgentProcessManager'){
    const lane={processManager:'chat',pluginProcessManager:'plugin',mcpStatusProcessManager:'mcp-status'}[node.name.getText(file)];
    if(!lane)throw Error('Unreviewed original Agent process manager');
    edits.push([node.initializer.getStart(file),node.initializer.end,`options.__natsumProcessManagers[${JSON.stringify(lane)}]`]);
   }ts.forEachChild(node,visit);}visit(file);
   if(edits.length!==4||creationClientPorts!==1)throw Error('Original Agent process/session DI points changed');
   let contents=source;for(const[start,end,value]of edits.sort((a,b)=>b[0]-a[0]))contents=contents.slice(0,start)+value+contents.slice(end);
   return {contents,loader:'ts'};
  });
  build.onResolve({filter:/^natsum-native-import-roots$/},()=>({path:fileURLToPath(new URL('./src/native-import-roots.mjs',import.meta.url))}));
  build.onLoad({filter:/claudeNativeSessionImportRepo\.ts$/},async args=>({contents:'import {natsumClaudeProjectRoots} from "natsum-native-import-roots";\n'+(await readFile(args.path,'utf8')).replace('return [...homes].map((homePath) => join(homePath, ".claude", "projects"));','return [...new Set([...homes].map((homePath) => join(homePath, ".claude", "projects")).concat(natsumClaudeProjectRoots(process.env.NATSUM_AUX_ROOT)))];'),loader:'ts'}));
  build.onLoad({filter:/memoryService\.ts$/},async args=>({contents:(await readFile(args.path,"utf8")).replace('return join(homedir(), ".gloom", "cli", "memories", "projects");','return process.env.NATSUM_PROJECT_MEMORY_ROOT || join(homedir(), ".gloom", "cli", "memories", "projects");'),loader:"ts"}));
  // 用户级技能发现要看到真实系统主目录；homedir 在 Natsum 工作进程里指向
  // features profile，NATSUM_SYSTEM_HOME 才是本机用户的真实 HOME。
  build.onLoad({filter:/skills[\\/]skillsService\.ts$/},async args=>({contents:(await readFile(args.path,"utf8")).replace('return envHome && envHome.length > 0 ? envHome : homedir();','return envHome && envHome.length > 0 ? envHome : process.env.NATSUM_SYSTEM_HOME?.trim() || homedir();'),loader:"ts"}));
  build.onLoad({filter:/terminalService\.ts$/},async args=>({contents:(await readFile(args.path,"utf8"))
   .replace('createRequire(import.meta.url)','createRequire(new URL("../../../frontend/gloom-app/package.json", import.meta.url))')
   .replace('nodePtyModulePromise = import("node-pty")','nodePtyModulePromise = Promise.resolve().then(() => require("node-pty"))'),loader:"ts"}));
  build.onResolve({filter:/^@gloom\/services\/node$/},()=>({path:fileURLToPath(new URL("./gloom-scheduler-entry.ts",import.meta.url))}));
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:"unshared-keyring",namespace:"natsum-credentials"}));
  build.onLoad({filter:/.*/,namespace:"natsum-credentials"},()=>({contents:'export class Entry{constructor(){throw Error("Natsum does not access the upstream credential store")}}',loader:"js"}));
  build.onResolve({filter:/^node:os$/},args=>args.namespace==="natsum-owned"?{path:"node:os",external:true}:{path:"profile-os",namespace:"natsum-owned"});
  build.onLoad({filter:/.*/,namespace:"natsum-owned"},()=>({contents:'import * as native from "node:os";export * from "node:os";export const homedir=()=>process.env.NATSUM_AUX_ROOT;export default {...native,homedir};',loader:"js"}));
 }}]};
for(const [entry,out] of [["./gloom-services-entry.ts","upstream-services.mjs"],["./gloom-local-extra-entry.ts","upstream-local-extra.mjs"],["../../frontend/gloom-app/packages/desktop/src/scheduler/index.ts","upstream-scheduler.mjs"]])
 await require("esbuild").build({...options,entryPoints:[fileURLToPath(new URL(entry,import.meta.url))],outfile:fileURLToPath(new URL("./src/"+out,import.meta.url))});
await import('./build-platform.mjs');
await import('./build-provider.mjs');
await import('./build-window-controller.mjs');
await import('./build-worktree.mjs');
await import('./build-source-server.mjs');
await import('../natsum-dsh/build-gateway.mjs');


await import('./build-native-protocol.mjs');
await import('./build-bots.mjs');
await import('./build-voice.mjs');
await import('./build-provisioning.mjs');
await import('./build-client-content.mjs');
await import('./build-feedback.mjs');
await import('./build-share.mjs');
await import('../natsum-source-server/build.mjs');
await import('../natsum-electron/build-host.mjs');
