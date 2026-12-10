// Original thirteen-member owner, with genuine Natsum native services and the
// configured first-party DeekSuck transport. No conversation projection here.
import {realpathSync} from 'node:fs';
import {isAbsolute} from 'node:path';
import {localCall,runtimeState} from './local-dispatch.mjs';
import {encodeServiceWire,decodeServiceWire} from './service-wire.mjs';
import {shareMethods} from './share-methods.mjs';
import {ConversationShareService,ConversationShareHttpClient,createLocalConversationShareArtifactSource} from './upstream-share.mjs';

const prefix='/api/harness/shares';
function loopback(value){const url=new URL(value);if(url.protocol!=='http:'||!['127.0.0.1','localhost','[::1]'].includes(url.hostname)||url.username||url.password||url.pathname!=='/'||url.search||url.hash)throw Error('Share raw transport requires the owned loopback service');return url.origin;}
const canonical=value=>{if(typeof value!=='string'||!isAbsolute(value))return null;try{return realpathSync(value);}catch{return null;}};

export function createNatsumConversationShareServices({profile,workspace,readProjects,resolveOrigin,request=localCall,rawOrigin=process.env.NATSUM_LOCAL_ORIGIN,agentService,sessionService,fetchImpl=fetch}){
 if(typeof resolveOrigin!=='function'||typeof readProjects!=='function')throw Error('Actual DeekSuck origin and registered project owner are required');
 const launch=canonical(workspace);if(!launch)throw Error('Share workspace is unavailable');
 const contexts=new Map();let closed=false;
 function assertWorkspace(path){const actual=canonical(path);if(actual!==launch&&!readProjects().some(project=>!project.deleted&&(!project.hostId||project.hostId==='local')&&project.roots.some(root=>canonical(root.rootPath)===actual)))throw Object.assign(Error('Sharing requires a registered local project'),{code:'workspace_not_registered'});if(!actual)throw Error('Share workspace is unavailable');return actual;}
 function context(){
  if(closed)throw Error('Conversation share owner is closed');
  const account=runtimeState.account,key=JSON.stringify([account?.origin??null,account?.userId??null,account?.cookie??null]);
  if(contexts.has(key))return contexts.get(key);if(contexts.size>=64)throw Error('Too many share identities; reconnect the local owner');
  let originPromise;const origin=()=>originPromise??=Promise.resolve().then(resolveOrigin).then(value=>{const url=new URL(value);if(!['http:','https:'].includes(url.protocol)||url.username||url.password||url.pathname!=='/'||url.search||url.hash)throw Error('Invalid DeekSuck share origin');return url.origin;});
  const local=()=>loopback(rawOrigin);
  async function native(service,method,args){
   const path=args[0]?.workspacePath??launch;assertWorkspace(path);
   const response=await request('gloom',{service,method,args:encodeServiceWire(args),executor:runtimeState.executor},account,path);
   const body=await response.json();if(!response.ok||body.error)throw Object.assign(Error(body.error?.message??'Native share service failed'),{...body.error,status:response.status});return decodeServiceWire(body.value);
  }
  const proxy=service=>new Proxy({}, {get:(_target,method)=>(...args)=>native(service,method,args)});
  const client=new ConversationShareHttpClient({baseUrl:'',resolveBaseUrl:async()=>(await origin())+'/api/harness',tokenProvider:async()=>null,resolveRequestAuth:async()=>account?{headers:{}}:null,apiClient:{request:async(input,init={})=>{
   const target=new URL(input);if(target.origin!==await origin()||!target.pathname.startsWith(prefix+'/'))throw Error('Unregistered share endpoint');
   const headers=new Headers(init.headers);if(headers.has('authorization'))throw Error('Website session is not a Gloom bearer token');
   if(init.body instanceof FormData){
    const match=target.pathname.match(/^\/api\/harness\/shares\/preparations\/([a-f0-9-]{36})\/artifacts$/i);if(!match)throw Error('Unregistered share upload');
    const root=local(),original=new Request(root+'/natsum-files/v1/natsum/shareUpload',{method:'POST',body:init.body});
    const ownedHeaders=new Headers(original.headers);ownedHeaders.set('Origin',root);ownedHeaders.set('X-Natsum-Intent','1');ownedHeaders.set('X-Natsum-Share-Preparation',match[1]);if(account)ownedHeaders.set('Cookie',account.cookie);
    return fetchImpl(original.url,{method:'POST',headers:ownedHeaders,body:original.body,duplex:'half',redirect:'error',signal:AbortSignal.timeout(init.timeoutMs??120000)});
   }
   const response=await request('conversationShare',{path:target.pathname+target.search,method:init.method??'GET',...(init.body?{body:JSON.parse(String(init.body))}:{})},account,launch);
   const result=await response.json();if(!response.ok)throw Object.assign(Error(result.error?.message??'Share request failed'),{code:result.error?.code,status:response.status});
   const wire=result.value;if(!wire||!Number.isInteger(wire.status))throw Error('Invalid share HTTP transport envelope');
   return Response.json(wire.value,{status:wire.status});
  }}});
  const service=new ConversationShareService({client,gloomAgentService:agentService??proxy('agent'),gloomSessionService:sessionService??proxy('session'),artifactSource:createLocalConversationShareArtifactSource(),conversationWorkspaceRoot:launch,resolveShareWebUrl:async()=>(await origin())+'/cn/share',download:async(input,init={})=>{
   const target=new URL(input),match=target.pathname.match(/^\/api\/harness\/shares\/([A-Za-z0-9._~-]+)\/artifacts\/([A-Za-z0-9._~-]+)$/);
   if(target.origin!==await origin()||!match||[...target.searchParams.keys()].some(key=>key!=='grant')||!target.searchParams.get('grant'))throw Error('Share artifact must belong to the configured publisher');
   const root=local();return fetchImpl(root+'/natsum-files/v1/natsum/shareDownload/'+encodeURIComponent(match[1])+'/'+encodeURIComponent(match[2])+target.search,{headers:{Origin:root,...(account?{Cookie:account.cookie}:{})},redirect:'error',signal:init.signal});
  }});
  // Class methods are non-enumerable. The complete directory is generated from
  // the original interface; event methods remain their original Event producer.
  const result={service};contexts.set(key,result);return result;
 }
 const conversationShare=Object.fromEntries(shareMethods.map(method=>[method,(...args)=>{
  const ctx=context();
  if(['preflight','publish'].includes(method))assertWorkspace(args[0]?.workspacePath);
  if(method==='getImportedConversation')assertWorkspace(args[0]?.workspacePath);
  if(method==='importShare'&&args[0]?.targetWorkspacePath&&args[0]?.targetWorkspaceKind!=='remote')assertWorkspace(args[0].targetWorkspacePath);
  return ctx.service[method](...args);
 }]));
 return {services:{conversationShare},dispose(){closed=true;contexts.clear();}};
}
