// Full original read/cache/report/bundle owners; only their remote transport is
// redirected to the actual DeekSuck source-owned publication endpoints.
import {join} from 'node:path';
import {mkdir,readFile,writeFile} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {runtimeState,localCall} from './local-dispatch.mjs';
import {clientContentMethods} from './client-content-methods.mjs';
import {createClientConfigService,createClientScenesService,createMarketingTouchService,createMarketingAssetRegistry,createCloudContentService,validateContentBundlePath} from './upstream-client-content.mjs';
const routes=new Map([['/api/v1/client/configs','/api/harness/client/configs'],['/api/v1/client/scenes','/api/harness/client/scenes'],['/api/v1/marketing/touch','/api/harness/client/marketing/touch'],['/api/v1/marketing/touch/action','/api/harness/client/marketing/touch/action']]);
const uuid=/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
export async function createNatsumClientContentServices({profile,appVersion,resolveOrigin,request=localCall,fetchImpl=fetch,mapContentLease}){
 if(typeof appVersion!=='string'||!appVersion||typeof resolveOrigin!=='function')throw Error('Actual app version and DeekSuck publication origin are required');
 await mkdir(profile,{recursive:true,mode:0o700});const file=join(profile,'client-content-device.json');let device;
 try{device=JSON.parse(await readFile(file,'utf8')).deviceId;}catch(error){if(error.code!=='ENOENT')throw error;device=randomUUID();try{await writeFile(file,JSON.stringify({deviceId:device})+'\n',{flag:'wx',mode:0o600});}catch(error){if(error.code!=='EEXIST')throw error;device=JSON.parse(await readFile(file,'utf8')).deviceId;}}
 if(!uuid.test(device))throw Error('Invalid source-owned client device identity');
 const contexts=new Map(),leases=new Map();let disposed=false;
 async function context(){
  if(disposed)throw Error('Published client content owner is closed');
  const origin=new URL(await resolveOrigin()).origin,account=runtimeState.account;
  if(!/^https?:/.test(origin))throw Error('Invalid DeekSuck publication origin');
  const key=JSON.stringify([origin,account?.userId??null,account?.cookie??null]);
  if(contexts.has(key))return contexts.get(key);
  if(contexts.size>=64)throw Error('Too many publication identities; reconnect the owner');
  const assetUrl=url=>{const target=new URL(url);if(target.origin!==origin||!/^\/api\/harness\/client\/assets\/[a-f0-9]{64}$/.test(target.pathname)||target.search||target.hash||target.username||target.password)throw Error('Published asset must belong to the configured DeekSuck origin');return target;};
  const assets=createMarketingAssetRegistry({allowLoopback:['127.0.0.1','localhost','[::1]'].includes(new URL(origin).hostname),fetch:async(input,init)=>fetchImpl(assetUrl(String(input)),{...init,redirect:'error',credentials:'omit'})});
  const apiClient={request:async(input,init={})=>{
   const url=new URL(input),path=routes.get(url.pathname);if(!path)throw Error('Unregistered published client endpoint');
   const headers={};for(const [name,value] of new Headers(init.headers))if(['x-client-language','x-device-mid','x-gloom-app-version'].includes(name))headers[name]=value;
   const response=await request('clientContent',{path:path+url.search,method:init.method??'GET',headers,...(init.body?{body:JSON.parse(String(init.body))}:{})},account,undefined,init.signal);
   const body=await response.json();if(!response.ok)throw Object.assign(Error(body.error?.message??'Published content request failed'),{code:body.error?.code,status:response.status});
   return Response.json(body.value);
  }};
  const config=createClientConfigService({apiClient,resolveRequestContext:()=>({endpointOrigin:origin,appVersion,platform:process.platform+'-'+process.arch})});
  const scenes=createClientScenesService({apiClient});
  const marketing=createMarketingTouchService({apiClient,getToken:async()=>null,getDeviceMid:()=>device,baseUrl:origin,appVersion,onSnapshot:snapshot=>{
   const check=value=>{if(!value||typeof value!=='object')return;if(typeof value.src==='string'&&typeof value.sha256==='string'){const url=assetUrl(value.src);if(!url.pathname.endsWith('/'+value.sha256))throw Error('Published asset hash does not match its owned URL');}for(const child of Object.values(value))if(typeof child==='object')check(child);};check(snapshot);assets.accept(snapshot);
  }});
  const cloud=createCloudContentService({cacheRoot:join(profile,'cache/client-content',randomUUID()),publishedAssets:assets});
  const cloudContent={
   readPublishedMedia:cloud.readPublishedMedia,
   async prepare(input){
    const prepared=await cloud.prepare(input),url=new URL(prepared.url),entry=url.pathname.split('/').slice(2).map(decodeURIComponent).join('/');
    leases.set(prepared.leaseId,{key,origin:url.origin});
    if(!mapContentLease)return prepared;
    try{return {...prepared,url:await mapContentLease({leaseId:prepared.leaseId,entry})};}
    catch(error){leases.delete(prepared.leaseId);await cloud.release({leaseId:prepared.leaseId});throw error;}
   },
   async release(input){
    const lease=leases.get(input.leaseId);if(lease&&lease.key!==key)throw Error('Published content lease belongs to a different viewer');
    await cloud.release(input);leases.delete(input.leaseId);
   },
  };
  const result={clientConfig:config,clientScenes:scenes,marketingTouch:marketing,cloudContent,close:async()=>{for(const [id,lease] of leases)if(lease.key===key)leases.delete(id);await cloud.disposeAllAndWait();}};contexts.set(key,result);return result;
 }
 // Built from the original interfaces, including inherited methods. Describing
 // the graph never resolves a website origin or fetches publication metadata.
 const services=Object.fromEntries(Object.entries(clientContentMethods).map(([name,methods])=>[name,Object.fromEntries(methods.map(method=>[method,async(...args)=>(await context())[name][method](...args)]))]));
 return {services,resolveContentLease({leaseId,path}){
  // Private host port only. The original random active lease is the capability
  // for already-public content; opaque sandbox subresources need no Cookie.
  const lease=leases.get(leaseId);if(disposed||!lease)throw Object.assign(Error('Published content lease is unavailable'),{code:'content_lease_not_found'});
  const valid=validateContentBundlePath(path);return {url:lease.origin+'/'+encodeURIComponent(leaseId)+'/'+valid.split('/').map(encodeURIComponent).join('/')};
 },async dispose(){if(disposed)return;disposed=true;await Promise.allSettled([...contexts.values()].map(owner=>owner.close()));contexts.clear();leases.clear();}};
}
