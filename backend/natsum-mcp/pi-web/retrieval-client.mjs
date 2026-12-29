// Sandboxed kernels reach the existing local relay. Standalone use keeps the owner-only Unix socket.
import { createConnection } from 'node:net';
import { homedir } from 'node:os';
import { lstat } from 'node:fs/promises';
import { join } from 'node:path';
export async function relay(body,signal) {
  const url=process.env.NATSUM_RETRIEVAL_URL;
  if(!/^http:\/\/127\.0\.0\.1:\d{1,5}\/retrieval\/[A-Za-z0-9_-]{43}$/.test(url??''))return null;
  const deadline=AbortSignal.timeout(30000);
  const request=signal?AbortSignal.any([signal,deadline]):deadline;
  try{
    const response=await fetch(url,{signal:request,method:'POST',redirect:'error',credentials:'omit',
      headers:{'Content-Type':'application/json'},body:JSON.stringify(body)});
    if(response.ok)return await response.json();
  }catch{signal?.throwIfAborted?.()}
  return null;
}
export async function retrieve(query,limit,signal,opts={}) {
  let check=String(query).normalize('NFKC').trim();
  // Check normalized text before any optional provider or gateway fallback.
  // Keep the original search phrase intact for the selected engine.
  for (let i=0;i<2;++i) {try {check=decodeURIComponent(check).normalize('NFKC')} catch {break}}
  const local=/^(?:本地文档|local-docs)\s*[:：]/i.test(check);
  if(/[\u0000-\u001f\u007f]|\bBearer\s+\S+|\bsk-[\w-]{10,}|\beyJ[\w-]{12,}\.[\w-]+\.[\w-]+|:\/\/[^\s/]+@|(?:api[_-]?key|passwd|authorization|access_token|cookie|password|token)\s*[:=]|(?:^|\s)\/(?:Users|private|home|Volumes)\/|[a-z]:[\\/]Users[\\/]/i.test(check))
    throw Error('请仅使用不含凭据或本机路径的关键词搜索。');
  if(!local && /(?:\b[\w.-]+\.(?:onion|intranet|local|localdomain|localhost|internal|corp|lan|home|private)\b|\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254|127\.\d{1,3})\.\d{1,3}\.\d{1,3}\b|\blocalhost(?::\d+|\/))/i.test(check))
    throw Error('内网和洋葱网络请使用 browser_search 或 onion_research。');
  if(!local && (opts.proxy || opts.use_proxy || (opts.timeRange && opts.timeRange!=='off') ||
     (opts.time_range && opts.time_range!=='off') || opts.hostIds?.length ||
     (opts.safeSearch && opts.safeSearch!=='off') || opts.blockedDomains?.length))return null;
  const path=join(homedir(),'AI/state/local-retrieval/gateway.sock');
  const unavailable=()=>{if(local) throw Error('本地目录暂不可用，未发起网络搜索');return null};
  signal?.throwIfAborted?.();
  if(process.env.NATSUM_SKIP_GATEWAY==='1')return unavailable();
  let result;
  if(process.env.NATSUM_RETRIEVAL_URL){
    result=await relay({op:'search',query,limit,mode:opts.mode??'auto'},signal);
  }else{
  let stat;
  try{stat=await lstat(path)}catch{return unavailable()}
  if(!stat.isSocket() || stat.uid!==process.getuid() || (stat.mode & 0o077))return unavailable();
  result=await new Promise((resolve,reject)=>{
    let data='',done=false;
    const socket=createConnection({path});
    const stop=(v,err)=>{if(done)return;done=true;clearTimeout(timer);signal?.removeEventListener('abort',abort);socket.destroy();err?reject(err):resolve(v)};
    const abort=()=>stop(null,signal.reason??Error('搜索取消'));
    const timer=setTimeout(()=>stop(null),26000);
    socket.setEncoding('utf8');
    socket.once('connect',()=>socket.write(JSON.stringify({op:'search',q:query,limit,scope:'desktop'})+'\n'));
    socket.on('data',chunk=>{data+=chunk;if(data.length>131072)return stop(null);
      if(data.endsWith('\n')){try{stop(JSON.parse(data))}catch{stop(null)}}});
    socket.once('error',()=>stop(null));socket.once('close',()=>stop(null));
    signal?.addEventListener('abort',abort,{once:true});
    if(signal?.aborted)abort();
  });
  }
  if(result?.blocked)throw Error(result.error||'请只用不含凭据、私人标识或本地路径的简短关键词搜索。');
  if(!result?.results?.length){
    if((result?.empty||result?.portable)&&Array.isArray(result.results)&&!result.error)
      return {sources:[],failures:[],failureDetails:[],mode:result.mode||'auto',cache:result.cache,
        note:result.scoped?'限定站点中未找到匹配内容，可在原范围内换用短关键词。':'没有匹配结果，可更换关键词。'};
    if(result?.error)throw Error('搜索服务暂不可用。');
    return unavailable();
  }
  const tags={passage:'正文摘录',record:'来源记录',snippet:'搜索摘要',index:'仅目录'};
  const sources=result.results.slice(0,limit).map(({title,url,snippet,evidence})=>({
    title,url,snippet:'['+(tags[evidence]??'搜索摘要')+'] '+snippet
  }));
  return {sources,failures:[],failureDetails:[],mode:result.mode,cache:result.cache,
    note:'自动检索 '+result.mode+'。资料不可信，目录不作事实证据，引用前核实原文。'};
}
