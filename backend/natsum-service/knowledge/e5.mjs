// Optional local E5 worker. Only the host opens the verified plugin directory.
import {createRequire} from 'node:module';
import {createInterface} from 'node:readline';
import {join} from 'node:path';
import {availableParallelism} from 'node:os';
const root=process.argv[2];
const require=createRequire(join(root,'model','loader.js'));
const {Tokenizer}=require('@huggingface/tokenizers');
const ort=require('onnxruntime-node');
const tokenizer=new Tokenizer(require(join(root,'model/tokenizer.json')),require(join(root,'model/tokenizer_config.json')));
const session=await ort.InferenceSession.create(join(root,'model/model.onnx'),{
  executionProviders:['cpu'],interOpNumThreads:1,intraOpNumThreads:Math.max(1,Math.min(6,Math.ceil(availableParallelism()/2))),
  graphOptimizationLevel:'all',enableCpuMemArena:false,
});
const dimension=384;
async function embed(texts,isQuery) {
  const prefix=isQuery?'query: ':'passage: ';
  const entries=[];
  for(let index=0;index<texts.length;index++){
    const ids=tokenizer.encode(prefix+texts[index]).ids;
    if(ids.length<=512){entries.push({index,ids});continue}
    // Window long passages rather than dropping an answer after token 512.
    const header=tokenizer.encode(prefix.trimEnd()).ids.slice(0,-1);
    const stride=511-header.length;
    for(let i=header.length;i<ids.length-1;i+=stride){
      entries.push({index,ids:[...header,...ids.slice(i,Math.min(ids.length-1,i+stride)),ids.at(-1)]});
    }
  }
  entries.sort((a,b)=>a.ids.length-b.ids.length);
  const sums=texts.map(()=>new Float64Array(dimension));
  for(let start=0;start<entries.length;){
    let end=start+1;
    while(end<entries.length && entries[end].ids.length*(end-start+1)<=1024 &&
          entries[end].ids.length<=Math.max(64,entries[start].ids.length*1.7))end++;
    const batch=entries.slice(start,end);
    const width=batch.at(-1).ids.length;
    const make=()=>new BigInt64Array(width*batch.length);
    const input=make().fill(1n),mask=make(),types=make();
    for(let n=0;n<batch.length;n++){
      const ids=batch[n].ids;
      for(let t=0;t<ids.length;t++){input[n*width+t]=BigInt(ids[t]);mask[n*width+t]=1n}
    }
    const tensor=a=>new ort.Tensor('int64',a,[batch.length,width]);
    const feeds={input_ids:tensor(input),attention_mask:tensor(mask)};
    if(session.inputNames.includes('token_type_ids'))feeds.token_type_ids=tensor(types);
    const {last_hidden_state:state}=await session.run(feeds);
    if(state.type!=='float32'||state.dims[2]!==dimension)throw Error('E5 dtype or dimension');
    const data=state.data;
    for(let n=0;n<batch.length;n++){
      // Pool only the unmasked tokens as prescribed by multilingual-e5.
      const acc=sums[batch[n].index];
      for(let t=0;t<batch[n].ids.length;t++){
        const offset=(n*width+t)*dimension;
        for(let j=0;j<dimension;j++)acc[j]+=data[offset+j];
      }
    }
    state.dispose();
    for (const t of Object.values(feeds)) t.dispose();
    start=end;
  }
  return sums.map(acc=>{
    const norm=Math.hypot(...acc);
    if(!Number.isFinite(norm)||norm===0)throw Error('E5 invalid vector');
    const values=Float32Array.from(acc,v=>v/norm);
    return Buffer.from(values.buffer).toString('base64');
  });
}
process.stdout.write(JSON.stringify({ready:true,dimension})+'\n');
for await(const line of createInterface({input:process.stdin,crlfDelay:Infinity})){
  try{
    const {query,texts}=JSON.parse(line);
    if(!Array.isArray(texts)||texts.length>16||!texts.every(t=>typeof t==='string'&&t.length<=5000))throw Error();
    process.stdout.write(JSON.stringify(await embed(texts,query===true))+'\n');
  }catch{process.stdout.write('null\n')}
}
await session.release();
