// Extract the pinned original AgentFacade wire adapters, not a second facade.
import {readFile,writeFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import {relative,dirname} from 'node:path';
const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
const ts=require('typescript');
const sourceUrl=new URL('../../frontend/gloom-app/packages/services/src/gloom-agent/gloomAgentService.ts',import.meta.url);
const source=await readFile(sourceUrl,'utf8'),file=ts.createSourceFile(sourceUrl.pathname,source,ts.ScriptTarget.Latest,true,ts.ScriptKind.TS);
const imports=new Map();
for(const node of file.statements)if(ts.isImportDeclaration(node)&&node.importClause?.namedBindings&&ts.isNamedImports(node.importClause.namedBindings))
 for(const item of node.importClause.namedBindings.elements)if(!item.isTypeOnly&&!node.importClause.isTypeOnly)imports.set(item.name.text,{module:node.moduleSpecifier.text,original:item.propertyName?.text??item.name.text});
const helpers=new Set(['buildWorkspaceRef','savedWorkflowScopeParam','coldResumeWorkspace']);
const rows=[];const used=new Set(['gloomProtocolMethods','resolveWorkspaceKey']);
const shareReads=new Set(['conversationRowsRangeV4','conversationAttachmentReadV4','conversationAttachmentStatV4','attachmentReadV4']);
function descendants(node,predicate){const result=[];function visit(n){if(predicate(n))result.push(n);ts.forEachChild(n,visit);}visit(node);return result;}
function closed(node){return descendants(node,ts.isIdentifier).every(n=>{
 const parent=n.parent;if(ts.isPropertyAccessExpression(parent)&&parent.name===n)return true;
 if(ts.isPropertyAssignment(parent)&&parent.name===n)return true;
 return ['params','workspace','undefined','Object','Array','String','Number',...helpers].includes(n.text);
});}
function visit(node){
 if(ts.isMethodDeclaration(node)&&node.body&&ts.isIdentifier(node.name)){
  const calls=descendants(node.body,n=>ts.isCallExpression(n)&&ts.isPropertyAccessExpression(n.expression)&&n.expression.name.text==='request'&&n.arguments.length>=3&&/^(gloomProtocolMethods|V4_METHODS)\./.test(n.arguments[0].getText(file)));
  if(calls.length===1){
   const call=calls[0],protocol=call.arguments[0].getText(file),schema=call.arguments[2];let body=call.arguments[1];
   if(shareReads.has(node.name.text)){
    if(ts.isIdentifier(body))body=descendants(node.body,ts.isVariableDeclaration).find(n=>n.name.getText(file)===body.text)?.initializer;
    if(!body||!ts.isIdentifier(schema)||!imports.has(schema.text))throw Error('Original shared read changed: '+node.name.text);
    for(const name of descendants(body,ts.isIdentifier).map(n=>n.text))if(imports.has(name))used.add(name);
    used.add('V4_METHODS');used.add(schema.text);
    rows.push({name:node.name.text,protocol,schema:schema.text,body:body.getText(file),decode:'value',line:file.getLineAndCharacterOfPosition(node.getStart(file)).line+1,
     setup:"const trusted={clientMode:params.trustedClientMode};if(!['desktop-continuous','web-remote-replayable'].includes(trusted.clientMode))throw Error('Trusted client mode required');const residentOnly=params.residency==='resident-only';"});
    return;
   }
   const key=protocol.split('.')[1];
   const readOnlyV4=protocol.startsWith('V4_METHODS.')&&/^(conversationWorkflowRun|conversationFileChanges|conversationFileRewindPreview|conversationPlans)/.test(key);
   if((readOnlyV4||/^(plugins|skills|mcp|workflows|workspaceHookTrust|sessionDebug|sessionSubagents)/.test(key))&&closed(body)&&ts.isIdentifier(schema)&&imports.has(schema.text)){
    const returns=node.body.statements.filter(ts.isReturnStatement);let decode='value';
    let returned=false;for(let current=call.parent;current&&current!==node;current=current.parent)if(ts.isReturnStatement(current)){returned=true;break;}
    if(!returns.length&&!returned)decode='undefined';
    else if(!returned){const last=returns.at(-1).expression;
     if(!descendants(last,n=>n===call).length){
      const variable=descendants(node.body,ts.isVariableDeclaration).find(n=>n.initializer&&descendants(n.initializer,x=>x===call).length);
      if(variable&&ts.isIdentifier(variable.name)&&last&&last.getText(file).startsWith(variable.name.text+'.'))decode=last.getText(file).replace(variable.name.text,'value');
      else return;
     }
    }
    if(protocol.startsWith('V4_METHODS.'))used.add('V4_METHODS');used.add(schema.text);rows.push({name:node.name.text,protocol,schema:schema.text,body:body.getText(file),decode,line:file.getLineAndCharacterOfPosition(node.getStart(file)).line+1});
   }
  }
 }
 ts.forEachChild(node,visit);
}
visit(file);
const grouped=new Map();
for(const name of used){const item=imports.get(name);if(!item)throw Error('Original import missing: '+name);const names=grouped.get(item.module)??[];names.push(item.original===name?name:item.original+' as '+name);grouped.set(item.module,names);}
let entry='// Generated from pinned original AgentFacade expressions; edit the build extractor.\n';
for(const [module,names]of grouped){const path=module.startsWith('.')?fileURLToPath(new URL(module,sourceUrl)):module.startsWith('@gloom/')?createRequire(sourceUrl).resolve(module):module;const local=path.startsWith('/')?relative(fileURLToPath(new URL('.',import.meta.url)),path):path;entry+=`import {${names.join(',')}} from ${JSON.stringify(path.startsWith('/')?(local.startsWith('.')?local:'./'+local):local)};\n`;}
for(const name of helpers){const node=file.statements.find(n=>ts.isFunctionDeclaration(n)&&n.name?.text===name);entry+=node.getText(file)+'\n';}
entry+="import {parseCommandEnvelope,clientHelloSchema} from '../../frontend/gloom-app/packages/shared/src/gloom-protocol-v4/index.ts';\n";
entry+="import {gloomSessionImportHistorySchema} from '../../frontend/gloom-app/packages/shared/src/gloom-protocol/index.ts';\nexport function validateNativeImport(value){return gloomSessionImportHistorySchema.parse(value);}\n";
entry+="import {sessionsIndexReconcileResultSchema} from '../../frontend/gloom-app/packages/shared/src/gloom-protocol-v4/sessions-index.ts';\nexport function validateNativeReconcile(value){return sessionsIndexReconcileResultSchema.parse(value);}\n";
entry+="import {gloomWorkspaceGenerateTextParamsSchema,gloomWorkspaceGenerateTextResultSchema} from '../../frontend/gloom-app/packages/shared/src/gloom-protocol/index.ts';\nexport function validateWorkspaceTextRequest(value){return gloomWorkspaceGenerateTextParamsSchema.parse(value);}\nexport function validateWorkspaceTextResult(value){return gloomWorkspaceGenerateTextResultSchema.parse(value);}\n";
entry+="export function validateNativeCommand({envelope,workspace}){const value={...envelope,workspace};const result=parseCommandEnvelope(value);if(!result.ok)throw result.error;return result.envelope;}\nexport function validateNativeClientHello(value){return clientHelloSchema.parse(value); }\n";
entry+='export const originalNativeMethods={\n'+rows.map(row=>`${JSON.stringify(row.name)}:{protocol:${row.protocol},sourceLine:${row.line},encode:(params)=>{const workspace=buildWorkspaceRef(params);${row.setup??''}return ${row.body};},decode:(value)=>{value=${row.schema}.parse(value);return ${row.decode};}}`).join(',\n')+'\n};\n';
entry+="export function encodeNativeProtocol({method,params}){const row=originalNativeMethods[method];if(!row)throw Error('Unknown original native method');return {method:row.protocol,params:row.encode(params)};}\nexport function decodeNativeProtocol({method,value}){const row=originalNativeMethods[method];if(!row)throw Error('Unknown original native method');return row.decode(value);}\n";
const entryPath=fileURLToPath(new URL('./native-protocol-entry.generated.ts',import.meta.url));
await writeFile(entryPath,entry);
await require('esbuild').build({entryPoints:[entryPath],outfile:fileURLToPath(new URL('./src/upstream-native-protocol.mjs',import.meta.url)),bundle:true,format:'esm',platform:'node',target:'node24',external:['*.node'],banner:{js:'import {createRequire} from "node:module";const require=createRequire(import.meta.url);'}});
const metadata={source:'frontend/gloom-app/packages/services/src/gloom-agent/gloomAgentService.ts',sha256:createHash('sha256').update(source).digest('hex'),methods:rows.map(({name,line})=>({name,line}))};
await writeFile(new URL('./src/native-protocol-methods.json',import.meta.url),JSON.stringify(metadata,null,2)+'\n');
console.log('Original native protocol adapters:',rows.length);
