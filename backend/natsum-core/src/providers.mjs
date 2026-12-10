// Original ProviderRuntime owns validation, atomic storage, revisions and events.
import {join} from "node:path";
import {fileURLToPath} from "node:url";
import {mkdir} from "node:fs/promises";
import {localCall} from "./local-dispatch.mjs";
import {createProviderConfigRuntime,createProviderRuntimeFromConfigRuntime,EmptyAccountProviderConfigSource,NodeModelSelectionConfigRepository,serializeRegistryProviderConfig,serializeRegistryModelConfig,compileModelOptionMaps} from "./upstream-provider.mjs";

const hostPorts=new WeakMap();
// Private in-process composition only. These ports are never an RPC service.
export const getNatsumProviderHostPorts=owner=>hostPorts.get(owner);

export async function createNatsumProviderServices({profile,workspace,request=localCall}) {
 await mkdir(profile,{recursive:true,mode:0o700});
 const personalConfigFilePath=join(profile,"providers.json");
 const configRuntime=createProviderConfigRuntime({
  gloomBuiltinFilePath:fileURLToPath(new URL("./provider-builtin.json",import.meta.url)),
  personalFilePath:personalConfigFilePath,
  // No Gloom remote/environment source or global legacy configuration is used.
 });
 const configuredDefaultSource=new NodeModelSelectionConfigRepository({personalRepository:configRuntime.personalRepository});
 const accountProviderSource=new EmptyAccountProviderConfigSource(configRuntime.configService);
 // EmptyAccountProviderConfigSource reads the current same-runtime built-in
 // revision; refresh does not contact Gloom or import the Deek account cookie.
 accountProviderSource.refresh=()=>accountProviderSource.read();
 const runtime=createProviderRuntimeFromConfigRuntime({
  configRuntime,accountSource:accountProviderSource,
  modelSelectionConfiguredDefaultSource:configuredDefaultSource,
  disposeModelSelectionConfiguredDefaultSource:()=>configuredDefaultSource.dispose(),
  testConnectivity:async input=>{
   try{
    const model=runtime.registryService.getModel(input.providerId,input.modelId);
    if(!model)throw Error("模型尚未进入可执行 Registry");
    const settings=await (await request("settings",{})).json();
    const current=settings?.value?.values?.["gloom.nativeModelSelection"];
    const selection={providerId:input.providerId,modelId:input.modelId,
     ...(current?.providerId===input.providerId&&current?.modelId===input.modelId&&current.options?{options:current.options}:{}),
    };
    const response=await request("modelText",{workspacePath:input.workspacePath||workspace,selection,prompt:"Reply with OK.",querySource:"model_connectivity"});
    const result=await response.json();
    if(!response.ok||!result?.value)throw Error(result?.error?.message||"模型测试没有返回有效响应");
    return {success:true};
   }catch(error){return {success:false,error:{code:error?.code,message:error instanceof Error?error.message:String(error)}};}
  },
 });
 try{await runtime.start();}catch(error){runtime.dispose();throw error;}
 const maps=new Map();
 const row=(provider,model)=>({
  providerId:provider.providerId,...(provider.providerName?{providerName:provider.providerName}:{}),modelId:model.modelId,
  revision:runtime.registryService.getSnapshot()?.registry.revision??0,
  providerConfig:serializeRegistryProviderConfig(provider.config),modelConfig:serializeRegistryModelConfig(model.config),
 });
 const providerRuntime={
  async listRoutes(){
   await runtime.start();
   const snapshot=runtime.registryService.getSnapshot();
   return snapshot.registry.providers.flatMap(provider=>provider.models.map(model=>row(provider,model)));
  },
  async resolveRoute(input){
   if(!input||typeof input.providerId!=="string"||typeof input.modelId!=="string")throw Error("需要供应商与模型标识");
   await runtime.start();
   const provider=runtime.registryService.getProvider(input.providerId),model=runtime.registryService.getModel(input.providerId,input.modelId);
   if(!provider||!model)throw Object.assign(Error("供应商或模型未启用、配置无效或已被移除"),{code:"provider_model_unavailable"});
   if(input.options!==undefined){
    const valid=runtime.registryService.validateSelection(input);
    if(!valid.ok)throw Object.assign(Error("模型选项无效："+valid.code),{code:valid.code});
   }
   return row(provider,model);
  },
  async mapRequest({specs,values,body}){
   if(!specs||!values||!body||typeof body!=="object"||Array.isArray(body))throw Error("模型参数映射输入无效");
   const key=JSON.stringify(specs);
   let compiled=maps.get(key);
   if(!compiled){compiled=compileModelOptionMaps(specs);if(maps.size>=128)maps.delete(maps.keys().next().value);maps.set(key,compiled);}
   return compiled.apply(body,values);
  },
 };
 const owner={providerSettings:runtime.providerSettings,providerRuntime,dispose(){hostPorts.delete(owner);maps.clear();runtime.dispose();}};
 hostPorts.set(owner,{runtime,modelSelection:runtime.modelSelection,personalRepository:configRuntime.personalRepository,personalConfigFilePath,accountProviderSource});
 return owner;
}
