// App-specific DeekSuck Pocket transport. Only the registered local Natsum
// handler is reachable, no arbitrary host, port, credentials or WebSocket mux.
import {request} from 'node:http';
import {setTimeout as wait} from 'node:timers/promises';
import {randomInt} from 'node:crypto';

const PART=64*1024;
const headers=new Set(['accept','content-type','user-agent','range','if-range','content-length','accept-encoding',
 'x-natsum-intent','x-natsum-workspace','x-natsum-executor','x-natsum-native-session',
 'x-natsum-native-route','x-natsum-native-method','x-natsum-feedback-upload','x-natsum-feedback-part',
 'x-natsum-share-preparation']);
const replyHeaders=new Set(['content-type','content-length','content-encoding','cache-control','content-disposition',
 'content-range','accept-ranges','location','x-natsum-version','etag','last-modified','vary',
 'content-security-policy','x-natsum-run-owner','x-natsum-executor','x-natsum-task',
 'x-natsum-permission','x-natsum-plan-active','x-natsum-mode-revision','x-natsum-native-mode']);
const documents=new Set(['/','/index.html','/manifest.webmanifest','/apple-touch-icon.png','/favicon-dark.svg',
 '/favicon.svg','/favicon.ico','/icon-192.png','/icon-512.png','/icon-maskable-512.png','/sw.js','/open-in-app/apps']);

function allowed({method,path}){
 if(!['GET','POST','HEAD','DELETE','PATCH','PUT'].includes(method)||
    typeof path!=='string'||path.length>32768||!/^[/]([^/\x00-\x20\\#]|$)/.test(path)||/[\x00-\x20\\#]/.test(path))return false;
 const route=path.split('?')[0];
 if(/%(?:2f|5c|00|2e)/i.test(route)||route.split('/').some(part=>part==='.'||part==='..'))return false;
 if(route.startsWith('/natsum-files/v1/'))return true;
 return (method==='GET'||method==='HEAD')&&(documents.has(route)||
  ['/assets/','/plugins/','/material-icons/','/pdfjs/'].some(p=>route.startsWith(p)));
}

async function configuration(){
 let data='';
 for await(const part of process.stdin){
  data+=part;
  if(data.length>4096)throw Error('Invalid configuration');
 }
 const {origin,port,auth,id,pid}=JSON.parse(data);
 const url=new URL(origin);
 if(url.origin!==origin||url.username||url.password||!Number.isSafeInteger(pid)||pid<=1||
    !(url.protocol==='https:'&&url.hostname==='ai.iphone5.cn'||
      ['https:','http:'].includes(url.protocol)&&['127.0.0.1','[::1]','localhost'].includes(url.hostname))||
    !Number.isInteger(port)||port<1||port>65535||!/^[a-f0-9]{32}$/.test(id)||
    typeof auth!=='string'||!auth.startsWith(id+':')||!/^[a-f0-9]{32}:[\w-]{43}$/.test(auth))throw Error('Invalid registration');
 url.protocol=url.protocol==='https:'?'wss:':'ws:';
 url.pathname='/api/harness/pocket/'+id;
 return {url,port,auth,pid};
}
function connect({port,url,auth}){
 return new Promise(resolve=>{
  const ws=new WebSocket(url);
  ws.binaryType='arraybuffer';
  const tasks=new Map();
  let ready=false,closed=false,last=Date.now();
  const send=message=>{if(ws.readyState===WebSocket.OPEN)ws.send(JSON.stringify(message))};
  function stop(id,error=false){
   const task=tasks.get(id);
   if(!task)return;
   tasks.delete(id);
   task.wake?.();
   task.req.destroy();
   if(error)send({op:'error',id});
  }
  function finish(terminal){
   if(closed)return;
   closed=true;
   clearInterval(heartbeat);
   for(const id of tasks.keys())stop(id);
   try{ws.close()}catch{}
   console.error('Disconnected');
   resolve({terminal,ready});
  }
  const heartbeat=setInterval(()=>{
   if(Date.now()-last>(ready?41000:17000))return finish(false);
   if(ready)send({op:'ping'});
  },11000);
  ws.onopen=()=>ws.send(auth);
  ws.onclose=event=>finish(event.code===1008);
  ws.onerror=()=>finish(false);
  function begin(row){
   const {id,method,path}=row;
   if(!ready||tasks.has(id)||tasks.size>=80||!allowed(row)){send({op:'error',id});return}
   const filtered=Object.fromEntries(Object.entries(row.headers??{}).filter(([k,v])=>
    headers.has(k)&&typeof v==='string'&&!/[\0\r\n]/.test(v)));
   filtered['x-natsum-remote-auth']=auth;
   filtered['x-natsum-client-mode']='web-remote-replayable';
   filtered.origin='http://127.0.0.1:'+port;
   const req=request({hostname:'127.0.0.1',port,method,path,headers:filtered,agent:false});
   const task={req,available:12};
   tasks.set(id,task);
   req.on('error',()=>stop(id,true));
   req.setTimeout(115000,()=>stop(id,true));
   req.on('response',async res=>{
    try{
     const response=Object.fromEntries(Object.entries(res.headers).filter(([k,v])=>replyHeaders.has(k)&&typeof v==='string'));
     send({op:'headers',id,status:res.statusCode,headers:response});
     for await(const bytes of res){
      for(let i=0;i<bytes.length;i+=PART){
       while(tasks.has(id)&&!task.available)await new Promise(done=>task.wake=done);
       while(tasks.has(id)&&ws.bufferedAmount>2**20)await wait(20);
       if(!tasks.has(id))return;
       const piece=bytes.subarray(i,i+PART),packet=Buffer.allocUnsafe(4+piece.length);
       packet.writeUInt32BE(id);
       piece.copy(packet,4);
       task.available--;
       ws.send(packet);
      }
     }
     if(tasks.delete(id))send({op:'end',id});
    }catch{stop(id,true)}
   });
  }
  ws.onmessage=event=>{
   last=Date.now();
   try{
    if(typeof event.data!=='string'){
     const bytes=Buffer.from(event.data);
     if(bytes.length<=4||bytes.length>PART+4)throw Error();
     const id=bytes.readUInt32BE(0),task=tasks.get(id);
     if(task&&!task.req.writableEnded)task.req.write(bytes.subarray(4),()=>send({op:'ack',id}));
     return;
    }
    if(event.data.length>65536)throw Error();
    const row=JSON.parse(event.data),{id,op}=row;
    if(op==='ready'){ready=true;console.error('Connected');return}
    if(op==='pong')return;
    if(!Number.isSafeInteger(id)||id<=0||id>0xfffffff0)throw Error();
    if(op==='request'){begin(row);return}
    const task=tasks.get(id);
    if(!task)return;
    if(op==='end')task.req.end();
    else if(op==='ack'){task.available=Math.min(12,task.available+1);task.wake?.();task.wake=undefined}
    else if(op==='cancel')stop(id);
   }catch{finish(false)}
  };
 });
}

try{
 const config=await configuration();
 setInterval(()=>{try{process.kill(config.pid,0)}catch{process.exit(0)}},4000).unref();
 let tries=0;
 while(true){
  const result=await connect(config);
  if(result.terminal)break;
  if(result.ready)tries=0;
  await wait(Math.min(30000,1500*2**Math.min(tries++,5))+randomInt(500));
 }
}catch{process.exitCode=1}
