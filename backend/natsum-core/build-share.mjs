import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {writeFile} from 'node:fs/promises';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
const ts=require('typescript'),file=fileURLToPath(new URL('../../frontend/gloom-app/packages/services/src/conversation-share/conversationShare.ts',import.meta.url));
const program=ts.createProgram([file],{target:ts.ScriptTarget.ESNext,module:ts.ModuleKind.ESNext,moduleResolution:ts.ModuleResolutionKind.Bundler,skipLibCheck:true,noEmit:true}),checker=program.getTypeChecker();
const declaration=program.getSourceFile(file).statements.find(node=>ts.isInterfaceDeclaration(node)&&node.name.text==='IConversationShareService');
const methods=checker.getPropertiesOfType(checker.getTypeAtLocation(declaration)).map(symbol=>symbol.getName());
await writeFile(new URL('./src/share-methods.mjs',import.meta.url),'// Generated from the original IConversationShareService.\nexport const shareMethods='+JSON.stringify(methods)+';\n');
await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./share-entry.ts',import.meta.url))],outfile:fileURLToPath(new URL('./src/upstream-share.mjs',import.meta.url)),bundle:true,platform:'node',format:'esm',target:'node24',external:['*.node'],banner:{js:'import{createRequire as shareRequire}from"node:module";const require=shareRequire(import.meta.url);'},plugins:[{name:'share-owned-auth',setup(build){
 build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:'not-used',namespace:'share-owned-auth'}));
 build.onLoad({filter:/.*/,namespace:'share-owned-auth'},()=>({contents:'export class Entry{constructor(){throw Error("Sharing uses the injected first-party account transport")}}',loader:'js'}));
}}]});
