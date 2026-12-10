import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {readFile} from 'node:fs/promises';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
const metadata=JSON.parse(await readFile(new URL('../../frontend/gloom-app/package.json',import.meta.url),'utf8'));
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./gloom-source-server-entry.ts',import.meta.url))],
 outfile:fileURLToPath(new URL('./src/upstream-source-server.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],
 banner:{js:'import {createRequire as natsumCreateRequire} from "node:module";const require=natsumCreateRequire(import.meta.url);'},
 define:{__GLOOM_VERSION__:JSON.stringify(metadata.version),__GLOOM_MIN_COMPATIBLE_VERSION__:JSON.stringify(metadata.gloomCompatibility?.minCompatibleVersion??metadata.version)},
 plugins:[{name:'owned-source-server',setup(build){
  build.onResolve({filter:/^@gloom\/services\/node$/},()=>({path:fileURLToPath(new URL('./gloom-source-server-node-entry.ts',import.meta.url))}));
  build.onLoad({filter:/sourceServerWorkspaceIdentityChannelServer\.ts$/},async args=>({contents:(await readFile(args.path,'utf8'))+'\nexport {mapTopicWireEvent as mapNatsumSourceTopicWireEvent};\n',loader:'ts'}));
  build.onLoad({filter:/packages\/server\/src\/source-server\/(transportAdapter|sourceServerProbe)\.ts$/},async args=>({contents:(await readFile(args.path,'utf8')).replaceAll('.gloom/server','.natsum/server'),loader:'ts'}));
  build.onLoad({filter:/packages\/server\/src\/remote\/create-backend\.ts$/},async args=>({contents:(await readFile(args.path,'utf8')).replace('target.privateKeyPath.replace(/^~/, homedir())','target.privateKeyPath.replace(/^~/, process.env.NATSUM_SYSTEM_HOME || homedir())'),loader:'ts'}));
  build.onResolve({filter:/^@gloom\/(rpc|services|client)$/},args=>({path:fileURLToPath(new URL('../../frontend/gloom-app/packages/'+args.path.slice(7)+'/src/index.ts',import.meta.url))}));
  build.onResolve({filter:/^@gloom\/server\//},args=>({path:fileURLToPath(new URL('../../frontend/gloom-app/packages/server/src/'+args.path.slice(14).replace(/\.js$/,'.ts')+(args.path.endsWith('source-server')?'/index.ts':''),import.meta.url))}));
  build.onResolve({filter:/^(?:ssh2|ws)$/},args=>({path:args.path,namespace:'natsum-source-dependency'}));
  build.onLoad({filter:/.*/,namespace:'natsum-source-dependency'},args=>({contents:
   'import {createRequire} from "node:module";const module=createRequire(new URL("../../../frontend/gloom-app/package.json",import.meta.url))('+JSON.stringify(args.path)+');'+
   (args.path==='ssh2'?'export const Client=module.Client;export default module;':'export const WebSocket=module.WebSocket??module;export const WebSocketServer=module.WebSocketServer;export default module;'),loader:'js'}));
  // The original RPC protocol is retained. Its debugging logger must not print
  // user messages or corrupt the JSONL service worker's stdout.
  build.onLoad({filter:/packages\/server\/src\/http\.ts$/},async args=>({contents:(await readFile(args.path,'utf8'))
   .replace('const loggedServer = new LoggingChannelServer(rawServer, log);','const loggedServer = rawServer;')
   .replace('processResourceTelemetry: true,','processResourceTelemetry: false,').replace('remoteConversationTelemetry: true,','remoteConversationTelemetry: false,')
   .replace(/const log = \(\.\.\.args: unknown\[\]\) =>\s*console\.log\(formatLogPrefix\("gloom-server:http", process\.pid\), \.\.\.args\);/,'const log = (..._args: unknown[]) => {};'),loader:'ts'}));
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'no-upstream-keyring',namespace:'natsum-source-credentials'}));
  build.onLoad({filter:/.*/,namespace:'natsum-source-credentials'},()=>({contents:'export class Entry{constructor(){throw Error("Natsum Source Server uses only its owned credential service")}}',loader:'js'}));
 }}]});
