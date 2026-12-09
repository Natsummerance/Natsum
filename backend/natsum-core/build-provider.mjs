// Build the original source Registry. No user configuration or credentials are read.
import {readFile,writeFile} from "node:fs/promises";
import {createRequire} from "node:module";
import {fileURLToPath} from "node:url";
const require=createRequire(new URL("../../frontend/gloom-app/package.json",import.meta.url));
const original=JSON.parse(await readFile(new URL("../../frontend/gloom-app/config/provider/gloom-builtin.json",import.meta.url),"utf8"));
const templates=original.config.providerConfigRules.templateRules.filter(rule=>!rule.templateId.startsWith("gloom")&&rule.config?.access?.type!=="gloom-account").map(rule=>{
 const clean=structuredClone(rule);
 if(clean.config?.access)delete clean.config.access.apiKey;
 if(clean.config?.api?.headers)clean.config.api.headers=Object.fromEntries(Object.entries(clean.config.api.headers).filter(([key])=>!/^(?:authorization|proxy-authorization|x-api-key|api-key)$/i.test(key)));
 return clean;
});
const ids=new Set(templates.map(rule=>rule.templateId));
const models=structuredClone(original.config.modelConfigRules);
models.templateModelRules=models.templateModelRules.filter(rule=>ids.has(rule.templateId));
models.builtinProviderModelRules=[];
const builtin={schemaVersion:1,revision:1,config:{providerConfigRules:{templateRules:templates,providerRules:[]},modelConfigRules:models}};
await writeFile(new URL("./src/provider-builtin.json",import.meta.url),JSON.stringify(builtin,null,2)+"\n");
await require("esbuild").build({
 entryPoints:[fileURLToPath(new URL("./provider-runtime-entry.ts",import.meta.url))],
 outfile:fileURLToPath(new URL("./src/upstream-provider.mjs",import.meta.url)),
 bundle:true,platform:"node",format:"esm",target:"node24",external:["*.node"],
 banner:{js:'import {createRequire as natsumProviderRequire} from "node:module";const require=natsumProviderRequire(import.meta.url);'},
 plugins:[{name:"provider-owned-storage",setup(build){
  // The shared Node barrel also exports keyring helpers. This Registry uses
  // its explicit private file repository and must not open another app's vault.
  build.onResolve({filter:/^@napi-rs\/keyring(?:-|$)/},()=>({path:"not-used",namespace:"natsum-provider-keyring"}));
  build.onLoad({filter:/.*/,namespace:"natsum-provider-keyring"},()=>({contents:'export class Entry{constructor(){throw Error("Provider Registry does not use the upstream credential store")}}',loader:"js"}));
 }}],
});
