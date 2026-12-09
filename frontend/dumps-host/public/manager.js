// Delegate lifecycle to original Cordis Entry.update(), including disposal and dependency checks.
window.createNatsumPluginManager = (ctx, bridge, report) => {
  const rows=window.__DUMPS_BOOT__.entries
  const entries=new Map([...ctx.loader.entries()].map(entry=>[entry.options.name,entry]))
  const protectedIds = new Set(['ui-layout','ui-settings','ui-plugin-manager','ui-sidebar','ui-chat','ui-session','ui-session-status',
    'ui-theme','ui-renderer','ui-secret-mask','ui-approval','ui-user-questions','ui-conversation'].map(id=>'@dumps/dumps-client-'+id))
  const dependents = new Map(rows.map(row=>[row.id,[]]))
  for (const row of rows) for (const dependency of new Set([...row.inject,...row.external.map(id=>id.replace(/\/client$/,''))])) {
    if(dependency!==row.id) dependents.get(dependency)?.push(row.id)
  }
  const eligible = id => {
    const row=rows.find(row=>row.id===id)
    return Boolean(row && !row.immediately && row.id.includes('-ui-') && !protectedIds.has(id) &&
      entries.has(id) && !dependents.get(id)?.length)
  }
  const inactive = () => rows.filter(row=>entries.get(row.id)?.disabled).map(row=>row.id)
  const info = () => bridge.inventory().map(({id,state,error})=>({
    entryId:id,moduleName:id,enabled:!entries.get(id)?.disabled,fiberPhase:state==='disabled'||state==='disposed'?null:state,
    ...(error?{diagnostic:error}:{}),...(eligible(id)?{patchId:id}:{readOnlyReason:'management-required'})
  }))
  const readAloudId='@dumps/dumps-client-ui-read-aloud', readAloudBundle='@dumps/dumps-read-aloud-bundle'
  const bundles = () => rows.map(({id,description,version})=>({
    name:id===readAloudId?readAloudBundle:id,description,version,official:true,availability:'installation',installed:true,optional:eligible(id),
    enabled:!entries.get(id)?.disabled,listedByDefault:true,removable:false,overrides:[],
    ...(!eligible(id)?{readOnlyReason:'management-required'}:{}),rows:[{rowId:id,entryId:id,moduleName:id}]
  }))
  const ok=value=>({ok:true,value})
  const fail=message=>({ok:false,error:{code:'natsum/plugin-state',message,details:{}}})
  let pending=Promise.resolve()
  const activeIds = () => new Set(bridge.inventory().filter(row=>row.state==='active').map(row=>row.id))
  const apply=async next=>{
    const before=activeIds()
    for(const [id,entry] of entries) if(eligible(id) && entry.disabled!==next.has(id)) {
      await entry.update({disabled:next.has(id)})
    }
    await ctx.loader.await()
    const active=activeIds()
    for(const id of before) if(!next.has(id)&&!active.has(id)) throw Error('插件仍被依赖，无法停用 · '+id)
    for(const id of next) if (!entries.get(id)?.disabled) throw Error('插件未能停用 · '+id)
    for(const row of rows) if(eligible(row.id)&&!next.has(row.id)&&!active.has(row.id)) throw Error('插件未能激活 · '+row.id)
  }
  async function transition(target, enabled, persist, initial) {
    if (target!==null && (!eligible(target)||typeof enabled!=='boolean')) return fail('该插件受其他组件依赖，需保持运行')
    const previous=new Set(inactive())
    const next=initial || new Set(previous)
    if(!initial) {
      if(target===null) next.clear()
      else if(enabled) next.delete(target)
      else next.add(target)
    }
    const changed=previous.size!==next.size||[...previous].some(id=>!next.has(id))
    try {
      if (changed) await apply(next)
      if (persist && (changed || target===null)) {
        const answer=await bridge.request('plugins/save',[[...next].sort(),bridge.getView().settingsRevision])
        if(!answer.ok) throw Error(answer.error.message)
      }
      return ok({changed,target:target||'natsum',enabled,stage:'enable',application:'applied'})
    } catch(error) {
      try {await apply(previous)} catch (rollback) {return fail(String(error.message)+' · 恢复失败 '+String(rollback.message))}
      return fail(error.message)
    } finally {
      report()
    }
  }
  const enqueue=(...args)=>{
    const work=pending.then(()=>transition(...args))
    pending=work.catch(()=>{})
    return work
  }
  const setEnabled=(id,enabled)=>enqueue(id,enabled,true)
  return {
    eligible, dependents, setEnabled,
    restore:()=>enqueue(null,true,true),
    load:()=>enqueue(null,true,false,new Set((bridge.getView().disabledPlugins||[]).filter(eligible))),
    async call(endpoint,args){
      switch(endpoint){
        case 'pluginInventory/list':return ok({managementAvailable:true,entries:info()})
        case 'pluginManager/listPlugins':return ok(info())
        case 'pluginManager/listBundles':return ok(bundles())
        case 'pluginManager/setPluginEnabled':case 'pluginManager/setBundleEnabled':return setEnabled(args[0]===readAloudBundle?readAloudId:args[0],args[1])
      }
    }
  }
}
