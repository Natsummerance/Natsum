mountNatsumStyles(head,page) {
  const styles=new DocumentStyles(head,this.ctx.modules)
  styles.mount()
  const portal=createDocumentPortal(page)
  const release=this.ctx.slots.provideRoot({props:{useDocumentPortal:()=>portal,useDocumentViewport:bindDocumentViewport(page)}})
  return ()=>{release();styles.dispose()}
}
mountNatsumSlot(container,reference,definition,report) {
  const jsx=react_jsx_runtime.jsx
  const host=this.ctx.slots.hostFace()
  const source=this.ctx.get('uiSession').bindingSource(reference)
  const {slot,options,owner}=definition
  function Outlet(){
    const binding=observableHook(source)(v=>v)
    if(!binding.key)return null
    return jsx(ScopeBindingProvider,{binding,children:jsx(SlotOutlet,{slotKey:slot,ownerProps:owner||{},opts:options,declaredInline:false,moduleName:'natsum'})})
  }
  const element=jsx(HostContext.Provider,{value:host,children:jsx(RootStandardProvider,{children:jsx(Outlet,{})})})
  const root=react_dom_client.createRoot(container,{onUncaughtError:report})
  root.render(element)
  return ()=>root.unmount()
}
