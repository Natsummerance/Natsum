/** Bind the existing quality hook to the private Natsum auxiliary relay. */
import type {ExtensionAPI} from '@earendil-works/pi-coding-agent';
import {compact} from '@earendil-works/pi-coding-agent';
import {streamSimpleOpenAICompletions} from '@earendil-works/pi-ai';
export default async function(pi:ExtensionAPI){
 const physical=Number(process.env.NATSUM_MAIN_REQUEST_CONTEXT_TOKENS);
 if(Number.isSafeInteger(physical)&&physical>0)pi.registerProvider('natsum',{api:'openai-completions',streamSimple:(model,context,options)=>streamSimpleOpenAICompletions({...model,contextWindow:physical},context,options)});
 const id=process.env.NATSUM_AUX_MODEL;if(!id)return;
 const {registerQualityCompaction}=await import('./quality-compaction.ts');
 const baseUrl=process.env.NATSUM_OPENAI_BASE_URL,apiKey=process.env.NATSUM_OPENAI_API_KEY;
 if(!baseUrl||!apiKey)throw Error('Natsum auxiliary relay is unavailable');
 const auxiliary={provider:'natsum_auxiliary',id,name:'Natsum 9B context summary',baseUrl,api:'openai-completions',
  reasoning:false,input:['text'],contextWindow:Number(process.env.NATSUM_AUX_CONTEXT_TOKENS??2097152),maxTokens:Number(process.env.NATSUM_AUX_MAX_TOKENS??32768),
  cost:{input:0,output:0,cacheRead:0,cacheWrite:0},compat:{supportsStore:false,supportsDeveloperRole:false,supportsReasoningEffort:false}};
 registerQualityCompaction(pi,compact,{auxiliary,apiKey,ensure:async()=>{},isConversation:model=>model?.provider==='natsum'&&model?.baseUrl===baseUrl});
}
