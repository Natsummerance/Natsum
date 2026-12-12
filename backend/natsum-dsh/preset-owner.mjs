import {configureCompaction} from './compaction.mjs';
// Join the official preset realm before the native agent accepts its first prompt.
// Native registries retain, mount and dispose all implementations; this is lifecycle glue.
export const inject=['agentPresets','agents','jobs'];
function presetOwner(ctx){
 const cancel=()=>{for(const agent of ctx.agents.list())if(agent.session.header.origin!=='subagent')agent.cancel({kind:'user'});};
 process.on('SIGUSR2',cancel);ctx.effect(()=>()=>process.off('SIGUSR2',cancel));
 // SDK session/wait owns the Agent tree. Observe the native jobs registry too:
 // its producers must settle before the transport disposes their process.
 // list() without a caller intentionally hides owned records; lifecycle events
 // supply the owning session so snapshots retain its access boundary.
 const owners=new Set(),publishOwned=()=>process.stdout.write(JSON.stringify({jsonrpc:'2.0',method:'natsum/jobs',params:{jobs:[...owners].flatMap(owner=>ctx.jobs.list(owner).filter(j=>j.owner===owner&&(j.status==='running'||j.status==='stopping')).map(j=>({id:j.id,owner:j.owner,status:j.status})))}})+'\n');
 ctx.effect(()=>ctx.jobs.events.subscribe({owners:'all'},event=>{const owner=event.job?.owner??event.owner;if(owner)owners.add(owner);publishOwned();}));
 ctx.on('agent/created',async({agent})=>{
  const registry=ctx.agentPresets;
  if(registry.composedPreset(agent.ctx))return;
  const stored=registry.presetForSession(agent.session);
  if(stored&&stored!==(process.env.NATSUM_DSH_PRESET??'standard'))throw Error('This native DSH session uses preset '+stored+'. Select the same preset or start a new session.');
  const preset=stored??process.env.NATSUM_DSH_PRESET??'standard';
  await registry.mount(agent.ctx,preset);
  configureCompaction(registry,agent);
  if(!stored)agent.session.append('agent-preset/selected',{agentPreset:preset});
  const plan=registry.serviceFor(agent,'planMode'),active=process.env.NATSUM_DSH_PLAN==='1';
  if(active&&!plan)throw Error('The native '+preset+' preset has no plan mode.');
  if(plan)plan.set(agent,active);
  const teams=registry.serviceFor(agent,'agentTeams');
  if(teams && agent.session.header.origin!=='subagent'){
   await teams.setEnabled(agent,process.env.NATSUM_DSH_TEAM!=='0');
  }
  process.stdout.write(JSON.stringify({jsonrpc:'2.0',method:'natsum/plan',params:{active,preset}})+'\n');
 });
}

presetOwner.inject=inject;
export default presetOwner;
