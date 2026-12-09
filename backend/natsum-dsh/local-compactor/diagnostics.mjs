// Reused native compaction integration; fixed source recorded in docs/compaction-source-lock.json.
/** Opt-in numeric diagnostics. No transcripts, prompts, summaries or raw errors. */
import {existsSync,appendFileSync} from 'node:fs';
const BASE=(process.env.NATSUM_NATIVE_PROFILE??process.env.HOME)+'/compaction-diagnostics/';
export function record(stage,engine,agent,error){
 if(!existsSync(BASE+'verification.enabled'))return;
 const row={time:Date.now(),stage};
 try{
  const m=engine.ctx?.tokenMeter?.measure(agent.session);
  if(m){
   for(const key of ['totalTokens','surfaceTokens'])if(Number.isFinite(m[key]))row[key]=m[key];
   row.baselineKind=['usage','estimate','estimated','provider-usage'].includes(m.baseline?.kind)?m.baseline.kind:'other';
   if(Number.isFinite(m.baseline?.tokens))row.baselineTokens=m.baseline.tokens;
   if(Array.isArray(m.nodes)){
    const tokens=m.nodes.map(n=>n.tokens).filter(Number.isFinite);
    row.firstNodeTokens=tokens[0]??0;row.nodeCount=m.nodes.length;row.maxNodeTokens=tokens.length?Math.max(...tokens):0;row.lastNodeTokens=tokens.at(-1)??0;
   }
  }
  const header=agent.session.requestHeader();
  row.toolCount=header?.tools?.length??0;row.toolSchemaChars=JSON.stringify(header?.tools??[]).length;
  const cfg=header?.config;
  if(Number.isFinite(cfg?.maxTokens))row.requestOutputLimit=cfg.maxTokens;
  const allowed=new Set(['summary','changed','commit','persistence','busy','cancelled','MAX_TOKENS','UNSUPPORTED_CONTENT']);
  for(let e=error,i=0;e&&i<6;e=e.cause,i++){
   if(allowed.has(e.code))row.errorCode=e.code;
   const match=/^summary is not smaller than the shadowed content \((\d+) estimated framed tokens >= (\d+)\)$/.exec(e.message??'');
   if(match){row.errorCode='native_not_smaller';row.framedSummaryTokens=Number(match[1]);row.shadowedTokens=Number(match[2]);}
  }
  if(error&&!row.errorCode)row.errorCode='other';
  appendFileSync(BASE+'verification-stats.jsonl',JSON.stringify(row)+'\n',{mode:0o600});
 }catch{/* Diagnostics must never change compaction behaviour. */}
}
export function attachDiagnostics(engine){
 const originals=[];
 for(const name of ['compactNow','compactIfNeeded']){
  const original=engine[name];if(typeof original!=='function')continue;
  const wrapped=async function(agent,...args){
   record(name+'_start',this,agent);
   try{const result=await original.call(this,agent,...args);record(name+'_returned',this,agent);return result;}
   catch(error){record(name+'_failed',this,agent,error);throw error;}
  };
  originals.push([name,original,wrapped]);engine[name]=wrapped;
 }
 return()=>{for(const [name,original,wrapped]of originals)if(engine[name]===wrapped)engine[name]=original;};
}

export function recordCall(options){
 if(!existsSync(BASE+'verification.enabled'))return;
 try{appendFileSync(BASE+'verification-stats.jsonl',JSON.stringify({time:Date.now(),stage:'llm_stream',requestOutputLimit:options.maxTokens??null,toolCount:options.tools?.length??0,toolSchemaChars:JSON.stringify(options.tools??[]).length,messageCount:options.messages?.length??0})+'\n',{mode:0o600});}catch{}
}
