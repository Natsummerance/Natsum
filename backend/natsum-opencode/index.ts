// OpenCode 的 ACP 在 command() 返回时即关闭本轮订阅，原生 /goal 其后才
// 生成 synthetic 消息。用上游插件 API 订阅该会话真实事件，不代替目标循环。
import {connect} from 'node:net';
import {createInterface} from 'node:readline';

const standard={'~standard':{version:1,vendor:'natsum',validate:value=>({value})}};
const definition={id:'opencode.goal',methods:{get:{input:standard,output:standard}},events:{}};
const events=['rpc.opencode.goal.changed','session.created','session.execution.started',
 'session.execution.succeeded','session.execution.failed','session.execution.interrupted',
 'session.text.delta','session.text.ended','session.reasoning.delta','session.reasoning.ended',
 'session.step.ended','session.tool.input.started',
 'session.tool.called','session.tool.progress','session.tool.success','session.tool.failed',
 'permission.asked','form.created','session.compaction.started','session.compaction.ended','session.compaction.failed'];

export default {
 id:'natsum-goal-events',
 async setup(ctx){
  const goal=ctx.rpc(definition),abort=new AbortController(),children=new Set(),pending=new Map();
  let sessionID,watch=false;
  const pipe=connect({host:'127.0.0.1',port:ctx.options.port});
  const write=value=>{if(!pipe.destroyed)pipe.write(JSON.stringify(value)+'\n');};
  const lines=createInterface({input:pipe,crlfDelay:Infinity});
  const end=()=>{
   abort.abort();lines.close();pipe.destroy();
   for(const done of pending.values())done(null);
   pending.clear();
  };
  pipe.on('error',end);pipe.on('close',end);
  pipe.once('connect',()=>write({method:'hello',params:{secret:ctx.options.secret}}));
  async function control(method,params){
   if(!params.sessionID||sessionID&&params.sessionID!==sessionID)throw Error('Invalid OpenCode session');
   sessionID=params.sessionID;
   if(method==='watch'){watch=true;return true;}
   if(method==='release'){watch=false;children.clear();return true;}
   if(method==='show')return goal.get({sessionID});
   if(method==='commands')return (await ctx.command.list()).data.map(c=>c.name);
   if(method==='wait'&&watch){await ctx.session.wait({sessionID});return true;}
   if(method==='interrupt'&&watch){await ctx.session.interrupt({sessionID});return true;}
   throw Error('Invalid OpenCode goal control');
  }
  lines.on('line',line=>{
   let msg;try{msg=JSON.parse(line);}catch{end();return;}
   const {id,method,params}=msg;
   if(!method){pending.get(id)?.(msg.result);pending.delete(id);return;}
   control(method,params).then(result=>write({id,result}),error=>write({id,error:{message:error.message}}));
  });
  function ask(method,data){
   return new Promise(resolve=>{pending.set(data.id,resolve);write({id:data.id,method,params:data});});
  }
  // Keep OpenCode's own shell input, output, tool ID and progress events.
  // Its compiled Bun binary cannot create named pipes under a restricted
  // token; execute this tool through the already-authenticated owner.
  if(ctx.options.windowsShell)await ctx.tool.transform(editor=>editor.update('shell',tool=>{
   tool.execute=async(input,call)=>{
    const start=Date.now(),id=call.id;
    const cancel=()=>write({method:'natsum.shell.cancel',params:{id}});
    call.signal.throwIfAborted();
    call.signal.addEventListener('abort',cancel,{once:true});
    try{
     if(pipe.destroyed)throw Error('Windows shell unavailable');
     const result=await ask('natsum.shell',{id,input});
     if(!result)throw Error('Command denied or interrupted');
     const {output,exitCode,signal}=result;
     const message=output||(signal?'Signal '+signal:'Exit '+exitCode);
     return {output:{exitCode,output,wallTimeSeconds:(Date.now()-start)/1000,...(signal?{signal}:{})},
      content:[{type:'text',text:message}],metadata:{status:'completed',exit:exitCode}};
    }finally{call.signal.removeEventListener('abort',cancel);}
   };
  }));
  async function respond(type,data){
   if(type==='permission.asked'){
    const choice=await ask(type,data);
    const decision=choice==='once'||choice==='always'&&data.save?.length?choice:'reject';
    return ctx.permission.reply({sessionID:data.sessionID,requestID:data.id,decision});
   }
   const form=data.form,answer=await ask(type,form);
   const target={sessionID:form.sessionID,formID:form.id};
   if(answer)try{return await ctx.session.form.reply({...target,answer});}catch{}
   return ctx.session.form.cancel(target);
  }
  void (async()=>{
   for await(const event of ctx.event.subscribe({types:events,signal:abort.signal})){
    if(!watch)continue;
    const {type,data}=event,owner=data.sessionID??data.form?.sessionID;
    if(type==='session.created'&&(data.parentID===sessionID||children.has(data.parentID)))children.add(owner);
    if(owner!==sessionID&&!children.has(owner))continue;
    if(type==='permission.asked'||type==='form.created'){
     void respond(type,data).catch(()=>{});continue;
    }
    write({method:type,params:data});
   }
  })().catch(end);
  return end;
 },
};
