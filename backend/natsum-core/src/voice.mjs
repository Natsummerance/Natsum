// Original IVoiceInputService lifecycle, adapted to VoiceStudio's existing local
// batch ASR endpoint. Audio is submitted only after finish; this is not live ASR.
import {randomUUID} from 'node:crypto';
import {readFile} from 'node:fs/promises';
import {basename,isAbsolute,join} from 'node:path';
import {createVoiceInputService} from './upstream-voice.mjs';

const MAX_PCM_BYTES=16000*2*600;
const ASR_IDS=['local-qwen-asr17','local-qwen-asr06'];
const unavailable=message=>Object.assign(Error(message),{code:'unavailable'});

function loopbackOrigin(input){
 const url=new URL(input);
 if(url.protocol!=='http:'||!['127.0.0.1','localhost','[::1]'].includes(url.hostname)||url.username||url.password||url.pathname!=='/'||url.search||url.hash)throw Error('VoiceStudio 只接受本机 HTTP origin');
 return url.origin;
}
function wav(pcm){
 const header=Buffer.alloc(44);header.write('RIFF');header.writeUInt32LE(36+pcm.byteLength,4);header.write('WAVEfmt ',8);header.writeUInt32LE(16,16);header.writeUInt16LE(1,20);header.writeUInt16LE(1,22);header.writeUInt32LE(16000,24);header.writeUInt32LE(32000,28);header.writeUInt16LE(2,32);header.writeUInt16LE(16,34);header.write('data',36);header.writeUInt32LE(pcm.byteLength,40);
 return new Blob([header,pcm],{type:'audio/wav'});
}
async function modelSize(key){
 // /v1/models lists only resident object keys. Match a readable alias first;
 // HF snapshot keys may instead be identified by their local config metadata.
 const direct=basename(key).match(/^Qwen3-ASR-(0\.6|1\.7)B(?:-|$)/i);
 if(direct)return direct[1];
 if(!isAbsolute(key))return null;
 let config;try{config=JSON.parse(await readFile(join(key,'config.json'),'utf8'));}catch{return null;}
 const named=String(config._name_or_path??config.name_or_path??'').match(/Qwen3-ASR-(0\.6|1\.7)B/i);
 if(named)return named[1];
 // Original Qwen3-ASR configs distinguish the two approved resident variants.
 if(config.model_type==='qwen3_asr'){
  const size=config.thinker_config?.text_config?.hidden_size??config.text_config?.hidden_size;
  return size===1024?'0.6':size===2048?'1.7':null;
 }
 return null;
}

export function createNatsumVoiceServices({origin=process.env.NATSUM_VOICE_STUDIO_ORIGIN??'http://127.0.0.1:8001',request=fetch,onError=()=>{}}={}){
 origin=loopbackOrigin(origin);const tickets=new Map(),sockets=new Set();const capability=randomUUID();let disposed=false;
 async function json(path,signal){
  const response=await request(origin+path,{signal,redirect:'error'});
  if(!response.ok)throw unavailable('VoiceStudio 元数据接口不可用');return response.json();
 }
 async function resident(){
  const signal=AbortSignal.timeout(5000);
  const [status,catalog]=await Promise.all([json('/local/voice-studio/models',signal),json('/v1/models',signal)]);
  if(status.manual!==true||status.operation)throw unavailable('请在 VoiceStudio 中完成模型手动加载或释放');
  for(const id of ASR_IDS){
   if(!status.models?.some(row=>row.id===id&&row.loaded===true))continue;
   const expected=id.endsWith('17')?'1.7':'0.6';
   for(const row of catalog.data??[]){
    if(typeof row.id==='string'&&await modelSize(row.id)===expected)return {id,key:row.id};
   }
  }
  throw unavailable('请先在 VoiceStudio 手动加载 Qwen3-ASR；没有自动加载模型');
 }
 function prune(){for(const [id,value] of tickets)if(value.expires<Date.now())tickets.delete(id);}
 function socketFor(model){
  let pcm=[],bytes=0,language='zh',finished=false,started=false;const controller=new AbortController();
  const socket={readyState:0,binaryType:'arraybuffer',onopen:null,onmessage:null,onerror:null,onclose:null,
   send(value){
    if(this.readyState!==1)return;
    if(typeof value==='string'){
     let control;try{control=JSON.parse(value);}catch{fail('failed',Error('语音控制数据无效'));return;}
     if(control.type==='cancel'){this.close();return;}
     if(control.type==='start'){
      if(started||control.audio?.encoding!=='pcm_s16le'||control.audio?.sample_rate!==16000||control.audio?.channels!==1){fail('failed',Error('只支持 16kHz 单声道 PCM16LE'));return;}
      started=true;language=control.language==='en-US'?'en':'zh';
      queueMicrotask(()=>emit({type:'started',provider:'voicestudio-batch',session_id:randomUUID()}));
     }else if(control.type==='finish'&&!finished){finished=true;void transcribe();}
     return;
    }
    if(finished)return;
    const chunk=value instanceof Uint8Array?value:new Uint8Array(value);
    if(bytes+chunk.byteLength>MAX_PCM_BYTES){fail('audio_limit_exceeded',Error('录音超过十分钟容量上限'));return;}
    pcm.push(Buffer.from(chunk));bytes+=chunk.byteLength;
   },
   close(code=1000){
    if(this.readyState===3)return;this.readyState=3;controller.abort();pcm=[];sockets.delete(this);
    this.onclose?.({code,wasClean:code===1000,reason:''});
   },
  };
  const emit=value=>{if(socket.readyState===1)socket.onmessage?.({data:JSON.stringify(value)});};
  function fail(code,error){if(socket.readyState!==1)return;onError(error);emit({type:'error',code});socket.close(1011);}
  async function transcribe(){
   if(!bytes||bytes%2){fail('audio_too_short',Error('录音为空或 PCM16 数据不完整'));return;}
   try{
    // Revalidate immediately before POST; ActivityGuard then enforces the same
    // manual residency on the original service without an automatic load route.
    const current=await resident();if(current.id!==model.id||current.key!==model.key)throw unavailable('已驻留 ASR 模型发生变化，请重新录音');
    if(controller.signal.aborted)return;
    const form=new FormData();form.set('file',wav(Buffer.concat(pcm,bytes)),'voice-input.wav');pcm=[];
    form.set('model',model.key);form.set('language',language);form.set('stream','false');form.set('response_format','ndjson');form.set('word_timestamps','false');
    const response=await request(origin+'/v1/audio/transcriptions',{method:'POST',body:form,headers:{'X-VoiceStudio-Model':model.id},signal:controller.signal,redirect:'error'});
    if(!response.ok){const detail=await response.text();throw Object.assign(Error(detail||'VoiceStudio 转写失败'),{code:response.status===409?'unavailable':response.status===429?'rate_limited':'failed'});}
    if(!response.body)throw Error('VoiceStudio 未返回转写流');
    const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='',text='';
    const line=raw=>{if(!raw.trim())return;const value=JSON.parse(raw);if(value.error)throw Error(value.error.message??'VoiceStudio 转写失败');if(typeof value.text==='string')text+=value.text;};
    try{while(true){const chunk=await reader.read();if(chunk.done)break;buffer+=decoder.decode(chunk.value,{stream:true});let end;while((end=buffer.indexOf('\n'))>=0){line(buffer.slice(0,end));buffer=buffer.slice(end+1);}}buffer+=decoder.decode();line(buffer);}finally{reader.releaseLock();}
    emit({type:'completed',text:text.trim(),audio_duration_ms:bytes/32});
   }catch(error){if(!controller.signal.aborted)fail(error.code??(error.name==='TimeoutError'?'upstream_timeout':'failed'),error);}
  }
  sockets.add(socket);setTimeout(()=>{if(socket.readyState===0){socket.readyState=1;socket.onopen?.({});}},0);
  return socket;
 }
 const voice=createVoiceInputService({
  getToken:async()=>capability,resolveOrigin:async()=>origin,
  apiClient:{request:async(url,options)=>{
   if(disposed)throw unavailable('语音输入已关闭');
   if(new URL(url).href!==origin+'/api/v1/asr/tickets'||options.headers?.Authorization!=='Bearer '+capability)throw Error('语音票据请求不属于当前本机 owner');
   try{const model=await resident();prune();const ticket=randomUUID();tickets.set(ticket,{model,expires:Date.now()+30000});return Response.json({code:0,data:{ticket,ws_path:'/natsum-owned-voice'}});}
   catch(error){onError(error);return Response.json({code:503,data:{error_code:'unavailable'}},{status:503});}
  }},
  createSocket:async url=>{
   const target=new URL(url),ticket=target.searchParams.get('ticket');prune();const reserved=tickets.get(ticket);tickets.delete(ticket);
   if(disposed||!reserved||target.host!==new URL(origin).host||target.pathname!=='/natsum-owned-voice')throw Error('语音票据已失效');
   return {socket:socketFor(reserved.model),viaProxy:false};
  },
 });
 // dispose belongs to the owner lifecycle, never to the public five-member RPC.
 const service=Object.fromEntries(['onEvent','start','sendAudio','finish','cancel'].map(key=>[key,voice[key]]));
 return {services:{voiceInput:service},dispose(){if(disposed)return;disposed=true;voice.dispose();for(const socket of sockets)socket.close();tickets.clear();}};
}
