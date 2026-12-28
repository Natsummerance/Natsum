// The original Host range/lease implementation remains responsible for reads,
// expiry, rotation, concurrency and backpressure. Only the same-origin URL and
// current first-party identity are adapted here for desktop and Pocket.
import {createHash} from 'node:crypto';
import {isAbsolute,relative,sep} from 'node:path';
import {createRemoteMediaPreviewProxy} from './upstream-local-extra.mjs';
import {runtimeState} from './local-dispatch.mjs';
import {previewDimensions} from './media-dimensions.mjs';

export function createNatsumMediaPreview({workspace,fileService}){
 const workspaceId=createHash('sha256').update(workspace).digest('hex'),contexts=new Map(),tokens=new Map();
 const identity=()=>JSON.stringify([runtimeState.account?.origin??null,runtimeState.account?.userId??null]);
 const relativeUrl=token=>'natsum-files/v1/natsum/media/'+workspaceId+'/'+token;
 const inside=path=>{
  if(typeof path!=='string'||!isAbsolute(path)||path.includes('\0'))return false;
  const child=relative(workspace,path);
  return child!==''&&child!=='..'&&!child.startsWith('..'+sep)&&!isAbsolute(child);
 };
 // 对话里的路径不代表用户选过其他已注册项目。先判目录，再解析软链，读取时重新核对。
 async function previewPath(path){
  if(inside(path)){
   const canonical=await fileService.resolvePath({path});
   if(inside(canonical))return canonical;
  }
  throw Error('Preview path is outside the active workspace');
 }
 const scopedMediaFiles={
  resolvePath:({path})=>previewPath(path),
  stat:async({path})=>fileService.stat({path:await previewPath(path)}),
  readFileRange:async params=>fileService.readFileRange({...params,path:await previewPath(params.path)}),
 };
 async function checkWorkspaceFiles({paths,includeMediaDimensions}){
  // 原生文件卡最多批量校验 15 项。一个不存在或未授权的引用不能吞掉同批有效成果。
  if(!Array.isArray(paths)||paths.length>15||paths.some(path=>typeof path!=='string'))throw Error('Invalid preview file list');
  const canonical=await Promise.all(paths.map(path=>previewPath(path).catch(()=>null)));
  const checked=await fileService.checkFilesExist({paths:canonical.filter(Boolean)});
  const present=new Set(checked.filter(item=>item.exists).map(item=>item.path));
  return Promise.all(paths.map(async (path,i)=>{
   const exists=present.has(canonical[i]);
   // 尺寸只在校验后按需获取。读取仍走同一个工作区守卫，未知或损坏的文件保留原入口。
   const dimensions=exists&&includeMediaDimensions===true
    ?await previewDimensions(scopedMediaFiles,canonical[i]).catch(()=>null):null;
   return {path,exists,...(dimensions?{dimensions}:{})};
  }));
 }
 async function readWorkspaceMedia(params){
  const path=await previewPath(params.path);
  const result=await fileService.readMediaPreview({...params,path});
  return {...result,path:params.path};
 }
 function context(){
  const key=identity();if(contexts.has(key))return contexts.get(key);
  if(contexts.size>=64)throw Error('Too many media identities; reconnect the owner');
  const proxy=createRemoteMediaPreviewProxy({fileService:scopedMediaFiles,scope:{kind:'remote',remoteSessionId:'natsum:'+key,workspaceIdentity:workspace,workspacePath:workspace}});
  const owner={...proxy,key,leases:new Map()};contexts.set(key,owner);return owner;
 }
 function forget(owner,id){
  const token=owner.leases.get(id);if(token)tokens.delete(token);
  owner.leases.delete(id);
 }
 function map(owner,id,url,expiresAt){
  const target=new URL(url);
  if(target.protocol!=='http:'||target.hostname!=='127.0.0.1'||!target.port||!/^\/__gloom_media\/[a-f0-9]{64}$/.test(target.pathname)||target.search||target.hash)throw Error('Invalid original media lease URL');
  // Closing a browser tab does not guarantee a release RPC. Retire obsolete URL
  // mappings at the original Host deadline even when the renderer disappeared.
  const now=Date.now();
  for(const lease of tokens.values())if(lease.expiresAt<=now)forget(contexts.get(lease.key),lease.id);
  const token=target.pathname.split('/').at(-1);forget(owner,id);
  owner.leases.set(id,token);tokens.set(token,{key:owner.key,id,url,expiresAt});return relativeUrl(token);
 }
 return {checkWorkspaceFiles,readWorkspaceMedia,service:{
  async prepare(input){const owner=context(),result=await owner.service.prepare(input);return {...result,url:map(owner,result.previewId,result.url,result.urlExpiresAt)};},
  async refreshPlaybackUrl(input){const owner=context(),result=await owner.service.refreshPlaybackUrl(input);return {...result,url:map(owner,input.previewId,result.url,result.expiresAt)};},
  async release(input){const owner=context();await owner.service.release(input);forget(owner,input.previewId);},
 },resolveResource({token}){
  const lease=tokens.get(token);
  if(!lease||lease.expiresAt<=Date.now())throw Object.assign(Error('Media preview lease is unavailable'),{code:'media_preview_not_found'});
  if(lease.key!==identity())throw Object.assign(Error('Media preview belongs to a different account'),{code:'media_preview_not_found'});
  return {url:lease.url};
 },async dispose(){tokens.clear();await Promise.allSettled([...contexts.values()].map(owner=>owner.dispose()));contexts.clear();}};
}
