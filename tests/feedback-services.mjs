// Original fifteen-member feedback owner; owned logs, mock JSON/raw loopback.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {once} from 'node:events';
import {mkdtemp,mkdir,writeFile,readFile,stat,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {randomUUID,createHash} from 'node:crypto';
import {createNatsumFeedbackServices} from '../backend/natsum-core/src/feedback.mjs';
import {createOriginalLocalServices,getOriginalLocalHostPorts} from '../backend/natsum-core/src/original-local-services.mjs';
import {withLocalAccount} from '../backend/natsum-core/src/local-dispatch.mjs';

test('all original feedback members preserve member auth, messages, raw chunks/progress/cancel and owned diagnostics',async()=>{
 const profile=await mkdtemp(join(tmpdir(),'natsum-feedback-')),previous=process.env.NATSUM_AUX_ROOT;process.env.NATSUM_AUX_ROOT=profile;
 const diagnostic=console.log;console.log=()=>{};
 const extras=createOriginalLocalServices({profile,workspace:profile,fileService:{},readProjectTree:()=>({projects:[],tasks:[]})}),ports=getOriginalLocalHostPorts(extras);
 await ports.credentialTransactionService.loadMany([]);
 const uploads=new Map(),tickets=new Map(),attachments=[],events=[],reveals=[],jsonCalls=[];let owner,origin,hold=false,receivedPart,createStarted;
 const received=new Promise(resolve=>receivedPart=resolve),creating=new Promise(resolve=>createStarted=resolve);
 const account={userId:1,origin:'http://fixture-site',cookie:'natsum_deeksuck_session='+'A'.repeat(43)};
 const run=fn=>withLocalAccount(account,fn);
 const server=createServer(async(req,res)=>{
  assert.equal(req.url,'/natsum-files/v1/natsum/feedbackUpload');assert.equal(req.headers.cookie,account.cookie);assert.equal(req.headers['x-natsum-intent'],'1');
  const parts=[];for await(const chunk of req)parts.push(chunk);const upload=uploads.get(req.headers['x-natsum-feedback-upload']),index=Number(req.headers['x-natsum-feedback-part']);
  assert.equal(index,upload.nextPartIndex);const bytes=Buffer.concat(parts);assert(bytes.length<=8*1024*1024);upload.parts.push(bytes);upload.nextPartIndex++;
  if(hold){receivedPart();return;}
  res.setHeader('content-type','application/json');res.end(JSON.stringify({value:{nextPartIndex:upload.nextPartIndex}}));
 });server.listen(0,'127.0.0.1');await once(server,'listening');origin='http://127.0.0.1:'+server.address().port;
 const request=async(action,body,captured,_workspace,signal)=>{
  if(action==='gloom'){assert.equal(body.service,'platform');assert.equal(body.method,'openInFileManager');reveals.push(body.args[0]);return Response.json({value:{success:true}});}
  assert.equal(action,'feedback');assert.equal(captured,account);jsonCalls.push(body.path);const url=new URL(body.path,origin),path=url.pathname.replace('/api/harness/feedback',''),data=body.body;let value;
  if(path==='/ticket'&&body.method==='POST'){
   if(data.title==='Cancel create'){createStarted();return new Promise((_,reject)=>signal.addEventListener('abort',()=>reject(new DOMException('Synthetic create canceled','AbortError')),{once:true}));}
   const id=randomUUID(),at=new Date().toISOString();value={ticket_id:id,title:data.title,status:'已解决',content:data.content,environment:data.environment,created_at:at,updated_at:at,messages:[],attachments:[]};tickets.set(id,value);value={code:0,data:value};
  }else if(path==='/ticket')value={code:0,data:{items:[...tickets.values()].slice(0,Number(url.searchParams.get('limit')??50)),total:tickets.size}};
  else if(/^\/ticket\/[^/]+\/message$/.test(path)){
   const id=path.split('/')[2],message={message_id:'1',content:data.content,sender_type:'user',created_at:new Date().toISOString()};tickets.get(id).messages.push(message);value={code:0,data:message};
  }else if(/^\/ticket\/[^/]+$/.test(path))value={code:0,data:tickets.get(path.split('/')[2])};
  else if(path==='/uploads'){
   const id=randomUUID();value={uploadId:id,partBytes:64*1024,nextPartIndex:0,state:'uploading'};uploads.set(id,{...data,...value,parts:[]});
  }else if(path.endsWith('/complete')){
   const upload=uploads.get(path.split('/')[2]),bytes=Buffer.concat(upload.parts);assert.equal(bytes.length,upload.total_bytes);assert.equal(createHash('sha256').update(bytes).digest('hex'),upload.sha256);
   const id=attachments.length+1;value={id,kind:upload.kind,filename:upload.file_name,size:bytes.length,sha256:upload.sha256,redacted:false,content_type:upload.content_type,download_url:'/api/harness/feedback/attachments/'+id,created_at:new Date().toISOString()};attachments.push({...value,bytes});tickets.get(upload.ticket_id).attachments.push({attachment_id:String(id),kind:upload.kind,file_name:upload.file_name,size:bytes.length,sha256:upload.sha256,content_type:upload.content_type,download_url:value.download_url,created_at:value.created_at});
  }else if(path.endsWith('/abort')){uploads.get(path.split('/')[2]).state='aborted';value={state:'aborted'};}
  else throw Error('Unexpected real-service dependency: '+path);
  return Response.json({value});
 };
 try{
  let metadataReads=0;const lazy=await createNatsumFeedbackServices({profile,hostPorts:ports,resolveOrigin:async()=>{metadataReads++;throw Error('Synthetic metadata unavailable');},rawOrigin:null,request});
  assert.equal(Object.keys(lazy.services.feedback).length,15);assert.equal((await lazy.services.feedback.getDeviceSnapshot()).nodeVersion,process.version);assert.equal(metadataReads,0,'local diagnostics/description do not resolve a remote origin');await lazy.dispose();
  owner=await createNatsumFeedbackServices({profile,hostPorts:ports,resolveOrigin:async()=>origin,rawOrigin:origin,request});const service=owner.services.feedback;
  assert.equal(Object.keys(service).length,15);
  const snapshot=await service.getDeviceSnapshot();assert.equal(snapshot.nodeVersion,process.version);assert.equal(snapshot.osPlatform,process.platform);
  const input={title:'Synthetic feedback',description:'Synthetic issue body',type:'feature',module:'其它',severity:'P2-中'};
  const ticket=await run(()=>service.create(input));assert.equal(ticket.type,'feature');
  await run(()=>service.create({...input,title:'Second synthetic feedback'}));
  const list=await run(()=>service.list({limit:1}));assert.equal(list.total,2);assert.equal(list.items[0].type,'feature');
  const detail=await run(()=>service.get(ticket.id));assert.equal(detail.status,'已解决');assert.equal(detail.type,'feature');
  const reply=await run(()=>service.comment(ticket.id,'Synthetic reply'));assert.equal(reply.body,'Synthetic reply');assert.equal((await run(()=>service.get(ticket.id))).comments.length,1);
  const create=run(()=>service.create({...input,title:'Cancel create'},{operationId:'cancel-create'}));await creating;await run(()=>service.cancelCreate('cancel-create'));await assert.rejects(create,/canceled/);
  const file=join(profile,'synthetic.bin'),bytes=Buffer.alloc(150000,37);await writeFile(file,bytes);
  const first=await run(()=>service.uploadAttachment(ticket.id,'other',{path:file,filename:'synthetic.bin',contentType:'application/octet-stream'}));assert.equal(first.size,bytes.length);assert.deepEqual(attachments[0].bytes,bytes);assert.equal(first.download_url,'natsum-files/v1/natsum/feedbackDownload/1');assert.equal((await run(()=>service.get(ticket.id))).attachments[0].sha256,first.sha256);
  const listener=run(()=>service.onDynamicUploadProgress('progress')(event=>events.push(event)));
  await run(()=>service.uploadAttachmentWithProgress(ticket.id,'other',{path:file},'progress'));assert(events.some(event=>event.phase==='preparing'));assert(events.some(event=>event.phase==='uploading'));assert(events.some(event=>event.phase==='complete'));listener.dispose();
  await run(()=>service.uploadAttachmentData(ticket.id,'other',{dataBase64:Buffer.from('Synthetic inline data').toString('base64'),filename:'../inline.txt',contentType:'text/plain'}));assert.equal(attachments.at(-1).filename,'inline.txt');
  hold=true;const cancelled=[];const cancelListener=run(()=>service.onDynamicUploadProgress('cancel-upload')(event=>cancelled.push(event)));
  const uploading=run(()=>service.uploadAttachmentWithProgress(ticket.id,'other',{path:file},'cancel-upload'));await received;await run(()=>service.cancelUpload('cancel-upload'));await assert.rejects(uploading,/cancel/i);assert(cancelled.some(event=>event.phase==='canceled'));assert([...uploads.values()].some(upload=>upload.state==='aborted'));cancelListener.dispose();hold=false;
  const logs=join(profile,'.gloom/v2/logs');await mkdir(logs,{recursive:true});await writeFile(join(logs,'synthetic.log'),'Synthetic diagnostic line\n');
  const archive=await run(()=>service.prepareCompactLogArchive());assert(archive.path.startsWith(profile));assert((await stat(archive.path)).size>0);await run(()=>service.revealLogArchive(archive.path));assert.deepEqual(reveals,[archive.path]);
  await assert.rejects(run(()=>service.cleanupPreparedLogArchive(file)),/does not belong/);assert.deepEqual(await readFile(file),bytes);
  await run(()=>service.cleanupPreparedLogArchive(archive.path));await assert.rejects(stat(archive.path));
  await run(()=>service.attachLogsFromExport(ticket.id));assert.equal(attachments.at(-1).kind,'log');assert.equal(attachments.at(-1).bytes.subarray(0,2).toString(),'PK');
  assert(!jsonCalls.some(path=>/access-token|upload-credential/.test(path)));assert.equal((await ports.credentialTransactionService.loadMany(['gloomjwttoken'])).gloomjwttoken,null);
 }finally{await owner?.dispose();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));if(previous===undefined)delete process.env.NATSUM_AUX_ROOT;else process.env.NATSUM_AUX_ROOT=previous;console.log=diagnostic;await rm(profile,{recursive:true,force:true});}
});
