// Original VoiceInput service + owned HTTP ASR fixture. No microphone/model is used.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {once} from 'node:events';
import {setTimeout as delay} from 'node:timers/promises';
import {createNatsumVoiceServices} from '../backend/natsum-core/src/voice.mjs';

async function fixture(){
 const state={loaded:true,requests:[],transcriptions:[],hold:false,aborted:0};
 const server=createServer(async(req,res)=>{
  state.requests.push([req.method,req.url]);
  if(req.url==='/local/voice-studio/models'){res.setHeader('content-type','application/json');res.end(JSON.stringify({manual:true,models:[{id:'local-qwen-asr17',loaded:state.loaded}],operation:null}));return;}
  if(req.url==='/v1/models'){res.setHeader('content-type','application/json');res.end(JSON.stringify({data:state.loaded?[{id:'/synthetic/Qwen3-ASR-1.7B-8bit'}]:[]}));return;}
  if(req.url==='/v1/audio/transcriptions'&&req.method==='POST'){
   const buffers=[];for await(const chunk of req)buffers.push(chunk);
   const body=Buffer.concat(buffers),form=await new Request('http://127.0.0.1/',{method:'POST',headers:req.headers,body}).formData();
   const record={guard:req.headers['x-voicestudio-model'],model:form.get('model'),language:form.get('language'),stream:form.get('stream'),format:form.get('response_format'),timestamps:form.get('word_timestamps'),wav:Buffer.from(await form.get('file').arrayBuffer())};
   state.transcriptions.push(record);
   res.setHeader('content-type','application/x-ndjson');res.write('{"text":"合成"}\n');
   if(state.hold){res.on('close',()=>{state.aborted++;});return;}
   const tail=Buffer.from('{"text":"尾包"}');res.write(tail.subarray(0,11));setTimeout(()=>res.end(tail.subarray(11)),5);return;
  }
  res.statusCode=404;res.end('No lifecycle or external service route is provided');
 });
 server.listen(0,'127.0.0.1');await once(server,'listening');
 const errors=[],owner=createNatsumVoiceServices({origin:`http://127.0.0.1:${server.address().port}`,onError:error=>errors.push(error)}),events=[];
 const subscription=owner.services.voiceInput.onEvent(value=>events.push(value));
 return {state,errors,events,voice:owner.services.voiceInput,async close(){owner.dispose();subscription.dispose();server.closeAllConnections();await new Promise(resolve=>server.close(resolve));}};
}
async function until(predicate,message){const deadline=Date.now()+3000;while(Date.now()<deadline){const value=predicate();if(value)return value;await delay(5);}assert.fail(message);}

test('original five-method lifecycle retains every queued PCM tail and submits only on finish to resident guarded local ASR',async()=>{
 const f=await fixture();try{
  for(const method of ['onEvent','start','sendAudio','finish','cancel'])assert.equal(typeof f.voice[method],'function');
  const first=Uint8Array.from({length:4096},(_,i)=>i%251),tail=Uint8Array.from([0x11,0x22,0x33,0x44]);
  await f.voice.start({attemptId:'queued',language:'zh-CN'});
  await f.voice.sendAudio({attemptId:'queued',chunk:first});
  await until(()=>f.events.some(e=>e.type==='started'),'original started event');
  assert.equal(f.state.transcriptions.length,0,'recording does not start inference before finish');
  await f.voice.sendAudio({attemptId:'queued',chunk:tail});await f.voice.finish({attemptId:'queued'});
  const completed=await until(()=>f.events.find(e=>e.type==='completed'),'final ASR response');
  assert.equal(completed.text,'合成尾包');assert.equal(f.errors.length,0);
  const call=f.state.transcriptions[0];assert.equal(f.state.transcriptions.length,1);assert.equal(call.guard,'local-qwen-asr17');assert.equal(call.model,'/synthetic/Qwen3-ASR-1.7B-8bit');assert.equal(call.language,'zh');assert.equal(call.stream,'false');assert.equal(call.format,'ndjson');assert.equal(call.timestamps,'false');
  assert.equal(call.wav.toString('ascii',0,4),'RIFF');assert.equal(call.wav.readUInt32LE(24),16000);assert.equal(call.wav.readUInt16LE(22),1);assert.equal(call.wav.readUInt16LE(34),16);assert.equal(call.wav.readUInt32LE(40),first.length+tail.length);assert.deepEqual(call.wav.subarray(44),Buffer.concat([first,tail]));
  assert(f.state.requests.every(([method,path])=>method==='GET'||path==='/v1/audio/transcriptions'),'no model load/start/global lifecycle route');
 }finally{await f.close();}
});

test('cold manual model rejects with original unavailable event and performs zero ASR/lifecycle requests',async()=>{
 const f=await fixture();try{
  f.state.loaded=false;await f.voice.start({attemptId:'cold',language:'en-US'});
  const error=await until(()=>f.events.find(e=>e.type==='error'),'cold model error');assert.equal(error.code,'unavailable');assert.equal(f.state.transcriptions.length,0);assert(f.state.requests.every(([method])=>method==='GET'));assert.match(f.errors[0].message,/手动加载/);
 }finally{await f.close();}
});

test('replacement drops old audio and cancel aborts the owned transcription stream without late result events',async()=>{
 const f=await fixture();try{
  await f.voice.start({attemptId:'old',language:'zh-CN'});await until(()=>f.events.some(e=>e.attemptId==='old'&&e.type==='started'),'first recording');
  await f.voice.sendAudio({attemptId:'old',chunk:Uint8Array.from([1,2])});
  await f.voice.start({attemptId:'new',language:'en-US'});await until(()=>f.events.some(e=>e.attemptId==='new'&&e.type==='started'),'replacement recording');
  await f.voice.sendAudio({attemptId:'old',chunk:Uint8Array.from([3,4])});
  await f.voice.sendAudio({attemptId:'new',chunk:Uint8Array.from([5,6,7,8])});f.state.hold=true;
  await f.voice.finish({attemptId:'new'});await until(()=>f.state.transcriptions[0],'transcription submitted');
  assert.deepEqual(f.state.transcriptions[0].wav.subarray(44),Buffer.from([5,6,7,8]));assert.equal(f.state.transcriptions[0].language,'en');
  await f.voice.cancel({attemptId:'new'});await until(()=>f.state.aborted,'cancel closes the original ASR response transport');
  assert(!f.events.some(e=>e.type==='completed'||e.type==='result'));assert.equal(f.errors.length,0);assert.equal(f.state.transcriptions.length,1);
 }finally{await f.close();}
});
