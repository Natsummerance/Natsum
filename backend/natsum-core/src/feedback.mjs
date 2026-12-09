// Original fifteen-member owner. Authentication uses the existing first-party
// account bridge; its cookie is never converted into a JWT or copied to disk.
import {open,realpath} from 'node:fs/promises';
import {createHash} from 'node:crypto';
import {request as httpRequest} from 'node:http';
import {runtimeState,localCall} from './local-dispatch.mjs';
import {createFeedbackService,FeedbackUploadCanceledError,setDataBaseDir} from './upstream-feedback.mjs';

function localOrigin(value){const url=new URL(value);if(url.protocol!=='http:'||!['127.0.0.1','localhost','[::1]'].includes(url.hostname)||url.username||url.password||url.pathname!=='/'||url.search||url.hash)throw Error('Feedback raw transport requires the existing loopback owner');return url.origin;}
const cancelled=signal=>{if(signal?.aborted)throw new FeedbackUploadCanceledError();};

function sendPart(origin,account,uploadId,index,bytes,signal){
 return new Promise((resolve,reject)=>{
  cancelled(signal);let finished=false;const done=(error,value)=>{if(finished)return;finished=true;signal?.removeEventListener('abort',abort);error?reject(error):resolve(value);};
  const request=httpRequest(origin+'/natsum-files/v1/natsum/feedbackUpload',{method:'POST',headers:{Origin:origin,'X-Natsum-Intent':'1',Cookie:account.cookie,'X-Natsum-Feedback-Upload':uploadId,'X-Natsum-Feedback-Part':String(index),'Content-Type':'application/octet-stream','Content-Length':String(bytes.byteLength)}},response=>{
   const parts=[];let size=0;response.on('data',chunk=>{size+=chunk.length;if(size>1024*1024){response.destroy(Error('Feedback response is too large'));return;}parts.push(chunk);});response.on('error',error=>done(error));response.on('end',()=>{
    let body;try{body=JSON.parse(Buffer.concat(parts).toString('utf8'));}catch{done(Error('Feedback part response is invalid'));return;}
    if(response.statusCode<200||response.statusCode>=300){done(Object.assign(Error(body.error?.message??'Feedback upload failed'),{code:body.error?.code,status:response.statusCode}));return;}
    done(null,body.value??body);
   });
  });
  const abort=()=>{const error=new FeedbackUploadCanceledError();request.destroy(error);done(error);};signal?.addEventListener('abort',abort,{once:true});
  request.on('error',error=>done(signal?.aborted?new FeedbackUploadCanceledError():error));
  // A single part is bounded to <=8MiB. Node's write callback retains the
  // original uploader's backpressure before completing this HTTP body.
  request.write(bytes,error=>{if(error){request.destroy(error);return;}request.end();});
 });
}

async function uploadByParts(input,{origin,account,call,send=sendPart}){
 const file=await open(input.filePath,'r');let upload;
 try{
  cancelled(input.signal);const before=await file.stat(),digest=createHash('sha256');if(before.size!==input.size)throw Error('Feedback file changed before upload');
  for await(const bytes of file.createReadStream({autoClose:false,start:0})){cancelled(input.signal);digest.update(bytes);}
  cancelled(input.signal);
  upload=await call('/uploads','POST',{ticket_id:input.ticketId,kind:input.kind,file_name:input.filename,content_type:input.contentType,total_bytes:before.size,sha256:digest.digest('hex'),...(input.messageId?{message_id:input.messageId}:{})},input.signal);
  if(typeof upload.uploadId!=='string'||!Number.isSafeInteger(upload.partBytes)||upload.partBytes<1||upload.partBytes>8*1024*1024||!Number.isSafeInteger(upload.nextPartIndex))throw Error('Invalid feedback upload admission');
  // Adapt the original V4 attachmentUploadTransaction sequence: bounded reads,
  // exact next-index ACK, progress only after ACK, then commit or owned abort.
  const totalParts=Math.ceil(before.size/upload.partBytes);
  if(upload.nextPartIndex<0||upload.nextPartIndex>totalParts)throw Error('Invalid feedback upload progress');
  for(let index=upload.nextPartIndex;index<totalParts;index++){
   cancelled(input.signal);const length=Math.min(upload.partBytes,before.size-index*upload.partBytes),bytes=Buffer.allocUnsafe(length);
   let offset=0;while(offset<length){const {bytesRead}=await file.read(bytes,offset,length-offset,index*upload.partBytes+offset);if(!bytesRead)throw Error('Feedback file changed during upload');offset+=bytesRead;}
   const response=await send(origin,account,upload.uploadId,index,bytes,input.signal);
   if(response.nextPartIndex!==index+1)throw Error('Invalid feedback part acknowledgement');
   input.onUploadProgress?.({uploadedBytes:Math.min((index+1)*upload.partBytes,before.size),totalBytes:before.size});
  }
  cancelled(input.signal);const after=await file.stat();if(after.size!==before.size||after.mtimeMs!==before.mtimeMs)throw Error('Feedback file changed during upload');
  const result=await call('/uploads/'+encodeURIComponent(upload.uploadId)+'/complete','POST',{},input.signal);
  if(before.size===0)input.onUploadProgress?.({uploadedBytes:0,totalBytes:0});return result;
 }catch(error){
  if(upload?.uploadId)try{await call('/uploads/'+encodeURIComponent(upload.uploadId)+'/abort','POST',{});}catch{/* Original error remains authoritative; server admission expires its owned spool. */}
  throw input.signal?.aborted?new FeedbackUploadCanceledError():error;
 }finally{await file.close();}
}

export async function createNatsumFeedbackServices({profile,hostPorts,resolveOrigin,request=localCall,rawOrigin=process.env.NATSUM_LOCAL_ORIGIN,sendPart:partTransport=sendPart,revealPath}){
 if(!hostPorts?.credentialPrivateService)throw Error('Feedback requires the same original private credential instance');
 setDataBaseDir(profile);const local=rawOrigin?localOrigin(rawOrigin):undefined,contexts=new Map();
 const remoteMethods=new Set(['create','list','get','comment','uploadAttachment','uploadAttachmentWithProgress','uploadAttachmentData','attachLogsFromExport']);
 function context(){
  const account=runtimeState.account,key=JSON.stringify([account?.origin??null,account?.userId??null,account?.cookie??null]);
  if(contexts.has(key))return contexts.get(key);if(contexts.size>=64)throw Error('Too many feedback identities; reconnect the owner');
  const origin=account?.origin?new URL(account.origin).origin:undefined,archives=new Set();
  const links=value=>{
   if(Array.isArray(value))return value.map(links);
   if(!value||typeof value!=='object')return value;
   return Object.fromEntries(Object.entries(value).map(([key,item])=>{
    if(['download_url','preview_url'].includes(key)&&typeof item==='string'){
     const url=new URL(item,origin),match=url.pathname.match(/^\/api\/harness\/feedback\/attachments\/(\d+)$/);
     if(url.origin!==origin||!match||url.search||url.hash)throw Error('Feedback attachment URL does not belong to its source owner');
     return [key,'natsum-files/v1/natsum/feedbackDownload/'+match[1]];
    }
    return [key,links(item)];
   }));
  };
  const call=async(path,method='GET',body,signal)=>{
   const response=await request('feedback',{path:'/api/harness/feedback'+path,method,...(body!==undefined?{body}:{})},account,undefined,signal);
   const result=await response.json();if(!response.ok)throw Object.assign(Error(result.error?.message??'Feedback service failed'),{code:result.error?.code,status:response.status});return links(result.value);
  };
  const service=createFeedbackService({credentialService:hostPorts.credentialPrivateService,
   resolveApiBaseUrl:async()=>(origin??new URL(await resolveOrigin()).origin)+'/api/v1',resolveRequestAuth:async()=>account?{headers:{}}:null,
   apiClient:{request:async(input,init={})=>{
    const url=new URL(input);if((origin&&url.origin!==origin)||!url.pathname.startsWith('/api/v1/feedback/'))throw Error('Unregistered feedback endpoint');
    const response=await request('feedback',{path:'/api/harness'+url.pathname.slice('/api/v1'.length)+url.search,method:init.method??'GET',...(init.body?{body:JSON.parse(String(init.body))}:{}),headers:Object.fromEntries(new Headers(init.headers))},account,undefined,init.signal);
    const result=await response.json();return Response.json(response.ok?links(result.value):result,{status:response.status});
   }},uploadAttachment:input=>{if(!local)throw Object.assign(Error('Feedback raw owner is unavailable'),{code:'feedback_transport_unavailable'});return uploadByParts(input,{origin:local,account,call,send:partTransport});},
   revealPath:async path=>{
    if(!archives.has(await realpath(path)))throw Error('Archive does not belong to this feedback owner');
    if(revealPath){await revealPath(path);return;}
    const response=await request('gloom',{service:'platform',method:'openInFileManager',args:[path]},account);
    const result=await response.json();if(!response.ok||result.value?.success!==true)throw Object.assign(Error(result.error?.message??result.value?.error??'Native reveal-file operation failed'),{code:result.error?.code});
   },
  });
  const prepare=service.prepareCompactLogArchive,cleanup=service.cleanupPreparedLogArchive;
  service.prepareCompactLogArchive=async(...args)=>{const archive=await prepare(...args);archives.add(await realpath(archive.path));return archive;};
  service.cleanupPreparedLogArchive=async path=>{const canonical=await realpath(path);if(!archives.has(canonical))throw Error('Archive does not belong to this feedback owner');await cleanup(path);archives.delete(canonical);};
  const result={service,account,archives};contexts.set(key,result);return result;
 }
 const initial=context().service,feedback=Object.fromEntries(Object.keys(initial).map(method=>[method,(...args)=>{
  const current=context();if(remoteMethods.has(method)&&!current.account)throw Object.assign(Error('请先登录 DeekSuck 后使用会员反馈'),{code:'login_required'});
  return current.service[method](...args);
 }]));
 return {services:{feedback},async dispose(){await Promise.allSettled([...contexts.values()].flatMap(context=>[...context.archives].map(path=>context.service.cleanupPreparedLogArchive(path))));contexts.clear();}};
}
