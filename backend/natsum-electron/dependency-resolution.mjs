// Source checkout dependency resolution only. The original npm packages remain
// the owners; no globals, copied node_modules tree or arbitrary remote loader.
import {registerHooks,createRequire} from 'node:module';
const sourcePackage=new URL('../../frontend/gloom-app/package.json',import.meta.url).href;
const sourceRequire=createRequire(sourcePackage);
export function createNatsumOriginalSourceRequire(url){
 const original=createRequire(url);
 const resolve=Object.assign((specifier,options)=>{
  try{return original.resolve(specifier,options);}catch(error){
   if(!['ERR_MODULE_NOT_FOUND','MODULE_NOT_FOUND'].includes(error?.code)||specifier.startsWith('.')||specifier.startsWith('/')||specifier.startsWith('#')||/^[a-z][a-z0-9+.-]*:/i.test(specifier))throw error;
   return sourceRequire.resolve(specifier,options);
  }
 },original.resolve);
 return new Proxy(original,{get(target,key,receiver){return key==='resolve'?resolve:Reflect.get(target,key,receiver);}});
}
export function installSourceDependencyResolution(){
 return registerHooks({resolve(specifier,context,nextResolve){
  try{return nextResolve(specifier,context);}catch(error){
   if(!['ERR_MODULE_NOT_FOUND','MODULE_NOT_FOUND'].includes(error?.code)||specifier==='electron'||specifier.startsWith('.')||specifier.startsWith('/')||specifier.startsWith('#')||/^[a-z][a-z0-9+.-]*:/i.test(specifier))throw error;
   return nextResolve(specifier,{...context,parentURL:sourcePackage});
  }
 }});
}
