// Configure the existing native summary backend; native region/checkpoint code remains its owner.
import {attach} from './local-compactor/index.mjs';
const configured=new WeakSet();
export function configureCompaction(registry,agent){
 const model=process.env.NATSUM_AUX_MODEL;if(!model)return;
 const engine=registry.serviceFor(agent,'compaction');
 if(!engine)throw Error('The native DSH preset has no compaction backend');
 if(configured.has(engine))return;configured.add(engine);
 const summary={summarizationProvider:'natsum_auxiliary',summarizationModel:model,maxTokens:Number(process.env.NATSUM_AUX_MAX_TOKENS??32768)};
 engine.config={...engine.config,...summary,modelPolicies:engine.config.modelPolicies.map(policy=>({...policy,...summary}))};
 // The host owns auxiliary service authorization/startup. The reused image
 // projection and native summarize call execute in the preset's own lifetime.
 const dispose=attach(engine,async()=>{},summary.summarizationProvider);
 agent.ctx.on('dispose',dispose);
}
