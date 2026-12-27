import {createEnvironment} from './environment.js'
import {install as registerGraph} from './bootstrap.js'
import {install as registerPlugins} from './plugins.js'
import {install as installKernel} from './kernel.js'
import {install as installCarriers} from './carriers.js'

const choices={
  preset:{slot:"conversation.hero.agentPreset",options:{}},
  presetLabel:{slot:"conversation.session.header.actions",options:{only:"agent-preset"}},
  plugins:{slot:"main",options:{entryKey:"plugins"}},
  trajectory:{slot:'conversation.view',options:{only:'trajectory'}},
  team:{slot:'conversation.session.panel.section',options:{only:'shared-tasks'}},
  timeline:{slot:'sidebar.right.pane.tab',options:{entryKey:'@dumps/dumps-timeline'}},
  stats:{slot:'conversation.view',options:{only:'stats'}},
  changes:{slot:'sidebar.right.pane.tab',options:{entryKey:'@dumps/dumps-experimental-client-ui-forge/changes'}}
}
function localFile(address,sessionId,root){
  const url=new URL(address)
  if(url.protocol!=='dumps-resource:' || url.hostname!=='file')throw Error('仅支持当前工作区的本地文件')
  const parts=url.pathname.split('/').slice(1).map(decodeURIComponent)
  const kind=parts.shift()
  if(parts.some(p=>p==='..'||p==='.'||p.includes('/')||p.includes('\\')))throw Error('工作区文件路径无效')
  if(kind==='session' && parts.shift()===sessionId)return parts.join('/')
  const absolute='/'+parts.join('/')
  if(kind==='absolute' && absolute.startsWith(root+'/'))return absolute.slice(root.length+1)
  throw Error('文件不在此工作区')
}
function tabFor(kind,sessionId,root,signal,onOpenFile){
  const address=kind==='changes'?'dumps-resource://forge-changes/'+encodeURIComponent(sessionId)+'/local':'@dumps/dumps-timeline'
  let commands
  const tab={id:'natsum-'+kind,kind:kind==='changes'?'forge-changes':'timeline',contentId:address,visible:true,signal,
    navigation:{address,revision:0},actions:{
      bindCommands(value){commands=value;return()=>{if(commands===value)commands=undefined}},
      openResource(value){if(!onOpenFile)throw Error('文件预览入口未连接');return onOpenFile(localFile(value,sessionId,root))},
      refresh(){return commands?.refresh?.()},
    }}
  const info={sidebar:{expanded:true,fullscreen:false},panel:{id:'gloom-'+kind,isFloating:false},tab}
  return ()=>info
}

export function createDumpsRuntime(port,options={}) {
  const env=createEnvironment(port,options), globals=env.globals
  const mounted=new Set()
  let ctx,modules,reference,releaseStyles,stopUploads,disposed=false,ready=false,sessionVersion=0,timer
  // Gloom owns the saved language. Update Dumps' locale service in place so a
  // settings change keeps the active session, component state and streams.
  function syncLocale(){
    const service=ctx?.get('locale')
    const language=document.documentElement.lang.toLowerCase().split('-')[0]
    const snapshot=service?.getSnapshot()
    if(!disposed&&snapshot&&snapshot.active!==language&&snapshot.locales.some(item=>item.id===language))
      service.setLocale(language)
  }
  const languageObserver=new MutationObserver(syncLocale)
  registerGraph(globals);registerPlugins(globals)
  const kernel=installKernel(globals)
  installCarriers(globals)
  const bridge=globals.NatsumDumps
  const rows=globals.__DUMPS_BOOT__.entries
  const inventory=()=>{
    const entries=new Map(ctx?.loader?[...ctx.loader.entries()].map(e=>[e.options.name,e]):[])
    return rows.map(({id,inject,remoteReferences})=>{
      const entry=entries.get(id),fiber=entry?.fiber
      const state=entry?.disabled?'disabled':fiber?kernel.STATE_LABELS[fiber.state]:'pending'
      return {id,state,missing:state==='pending'&&fiber?Object.keys(fiber.inject).filter(k=>ctx.get(k)===undefined):[],
        dependencies:inject.filter(key=>kernel.STATE_LABELS[entries.get(key)?.fiber?.state]!=='active'),
        unavailable:(remoteReferences||[]).filter(key=>bridge.unavailable().includes(key)),
        error:modules?.importError(id)?.message,canToggle:bridge.manager?.eligible(id)||false,dependents:bridge.manager?.dependents.get(id)||[]}
    })
  }
  bridge.inventory=inventory
  bridge.dynamicInventory=()=>ctx?.get("dynamicCordisRunner")?.getSnapshot()
  const report=error=>{if(!disposed)bridge.post({type:'status',mounted:ready,plugins:inventory(),inspectProviders:[...(bridge.inspectProviders?.values()||[])],unavailable:bridge.unavailable(),error})}
  function unmount(s){s.controller?.abort();s.controller=undefined;s.release?.();s.release=undefined}
  function render(s){
    unmount(s)
    if(!reference || reference.sessionId!==bridge.getView().sessionId || !ready || disposed)return
    const id=reference.sessionId,kind=s.kind==='tools'?'changes':s.kind,choice=choices[kind],controller=new AbortController()
    s.controller=controller
    const definition={...choice,options:{...choice.options,...(choice.slot==='sidebar.right.pane.tab'?{
      hookContext:{natsumTab:tabFor(kind,id,bridge.getView().root,controller.signal,s.onOpenFile)}}:{})}}
    s.release=ctx.uiRenderer.mountNatsumSlot(s.surface.container,reference,definition,error=>{s.surface.container.textContent='插件未能显示 · '+String(error?.message||error)})
  }
  async function selectSession(id){
    if(!ctx || !ready || disposed)return
    const version=++sessionVersion
    if(reference?.sessionId===id){for(const s of mounted)if(!s.release)render(s);return}
    for(const s of mounted)unmount(s)
    if(!ctx.sessions.list.getSnapshot().byId[id]){
      const listing=await ctx.remote.session.list({})
      if(disposed || version!==sessionVersion)return
      // 宿主目录缺席不应挡住挂载：主视图按 id 挂载本会话，目录只是确认位。
      const summary=(listing.ok && listing.value?.items?.find(row=>row.sessionId===id)) || {sessionId:id}
      ctx.sessions.handleSessionAdded(summary)
    }
    const old=reference
    reference=ctx.sessions.retain(id,{source:'mainView',facets:{conversation:true}})
    old?.release()
    try{await reference.ready
      if(!disposed && version===sessionVersion)for(const s of mounted)render(s)
    }catch(error){if(!disposed && version===sessionVersion)report(error.message)}
  }
  async function start(){
    await bridge.ready
    if(disposed)return
    const base=new URL('./',import.meta.url)
    const asset=ref=>new URL(ref,base).href
    const loadBundle=async url=>{
      const target=new URL(url,base)
      if(target.origin!==base.origin || !target.pathname.startsWith(base.pathname+'plugins/@dumps/') || !/\/client\.[A-Za-z0-9._-]+\.js$/.test(target.pathname))throw Error('无法加载未登记的插件分块')
      const mod=await import(target.href);mod.install(globals)
    }
    modules=globals.__ModuleLoader__.create({boot:globals.__DUMPS_BOOT__,staticModules:kernel.getStaticModules(),resolveAsset:asset,loadBundle})
    ctx=new kernel.Context()
    await Promise.all(modules.manifest.plugins.filter(r=>r.immediately).map(r=>modules.prefetch(r.id)))
    await kernel.bootClient({ctx,modules,manifest:modules.manifest})
    if(disposed)return
    languageObserver.observe(document.documentElement,{attributes:true,attributeFilter:['lang']})
    syncLocale()
    bridge.manager=globals.createNatsumPluginManager(ctx,bridge,()=>report())
    const result=await bridge.manager.load()
    if(!result.ok)throw Error(result.error.message)
    releaseStyles=ctx.uiRenderer.mountNatsumStyles(env.document.head,env.document)
    const uploads=ctx.get('conversation')?.fileUploads
    let receipts=new Map()
    stopUploads=uploads?.subscribe(()=>{
      const next=new Map()
      for(const item of Object.values(uploads.getSnapshot()))if(item.status==='ready'&&item.receiptId)next.set(item.receiptId,receipts.get(item.receiptId)||bridge.getView().sessionId)
      for(const [receipt,id] of receipts)if(!next.has(receipt))void bridge.request('files/release',[id,receipt])
      receipts=next
    })
    ready=true
    bridge.onSession=selectSession
    await selectSession(bridge.getView().sessionId)
    const changed=()=>{clearTimeout(timer);timer=setTimeout(report,80)}
    ctx.on('internal/status',changed);bridge.onUnavailable=changed
    report()
  }
  const startup=start().catch(e=>report(String(e?.message||e)))
  return {
    mount(element,kind,onOpenFile){
      if(!choices[kind==='tools'?'changes':kind])throw Error('未知插件插槽')
      const s={surface:env.surface(element),kind,onOpenFile}
      mounted.add(s);render(s)
      return ()=>{mounted.delete(s);unmount(s);s.surface.dispose()}
    },
    async dispose(){
      disposed=true;clearTimeout(timer);sessionVersion++;languageObserver.disconnect()
      for(const s of mounted){unmount(s);s.surface.dispose()}mounted.clear()
      reference?.release();stopUploads?.();releaseStyles?.();bridge.dispose()
      try{await startup;await ctx?.fiber.dispose();await modules?.dispose()}finally{env.dispose()}
    }
  }
}
