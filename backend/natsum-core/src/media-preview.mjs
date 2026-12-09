// The original Host range/lease implementation remains responsible for reads,
// expiry, rotation, concurrency and backpressure. Only the same-origin URL and
// current first-party identity are adapted here for desktop and Pocket.
import {createHash} from 'node:crypto';
import {createRemoteMediaPreviewProxy} from './upstream-local-extra.mjs';
import {runtimeState} from './local-dispatch.mjs';

export function createNatsumMediaPreview({workspace,fileService}){
 const workspaceId=createHash('sha256').update(workspace).digest('hex'),contexts=new Map(),tokens=new Map();
 const identity=()=>JSON.stringify([runtimeState.account?.origin??null,runtimeState.account?.userId??null]);
 const relativeUrl=token=>'natsum-files/v1/natsum/media/'+workspaceId+'/'+token;
 function context(){
  const key=identity();if(contexts.has(key))return contexts.get(key);
  if(contexts.size>=64)throw Error('Too many media identities; reconnect the owner');
  const proxy=createRemoteMediaPreviewProxy({fileService,scope:{kind:'remote',remoteSessionId:'natsum:'+key,workspaceIdentity:workspace,workspacePath:workspace}});
  const owner={...proxy,key,leases:new Map()};contexts.set(key,owner);return owner;
 }
 function map(owner,id,url){
  const target=new URL(url);
  if(target.protocol!=='http:'||target.hostname!=='127.0.0.1'||!target.port||!/^\/__gloom_media\/[a-f0-9]{64}$/.test(target.pathname)||target.search||target.hash)throw Error('Invalid original media lease URL');
  const token=target.pathname.split('/').at(-1),previous=owner.leases.get(id);if(previous)tokens.delete(previous);
  owner.leases.set(id,token);tokens.set(token,{key:owner.key,url});return relativeUrl(token);
 }
 return {service:{
  async prepare(input){const owner=context(),result=await owner.service.prepare(input);return {...result,url:map(owner,result.previewId,result.url)};},
  async refreshPlaybackUrl(input){const owner=context(),result=await owner.service.refreshPlaybackUrl(input);return {...result,url:map(owner,input.previewId,result.url)};},
  async release(input){const owner=context();await owner.service.release(input);const token=owner.leases.get(input.previewId);if(token)tokens.delete(token);owner.leases.delete(input.previewId);},
 },resolveResource({token}){
  const lease=tokens.get(token);
  if(!lease)throw Object.assign(Error('Media preview lease is unavailable'),{code:'media_preview_not_found'});
  if(lease.key!==identity())throw Object.assign(Error('Media preview belongs to a different account'),{code:'media_preview_not_found'});
  return {url:lease.url};
 },async dispose(){tokens.clear();await Promise.allSettled([...contexts.values()].map(owner=>owner.dispose()));contexts.clear();}};
}
