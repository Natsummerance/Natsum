// Local, read-only subset of Dumps' experimental/client-ui-forge Remote.
// Only the current Session can reach the host's bounded Git reader.
;(() => {
  const rescans = new EventTarget()
  const ok = value => ({ok:true, value})
  const unavailable = () => ({ok:false, error:{code:'forgePanel/unavailable',
    message:'此工作台仅提供当前工作区的只读 Git 变更和差异预览', details:{}}})
  const invoke = (request, session, params, signal) => request('forgePanel/natsum', [session, params], signal)

  function call(endpoint, [session, first, second], signal, request) {
    switch (endpoint) {
      case 'forgePanel/localDiff': return invoke(request,session,{op:'localDiff',scope:first},signal)
      case 'forgePanel/localText': return invoke(request,session,{op:'localText',scope:first,path:second},signal)
      case 'forgePanel/diffBases': return invoke(request,session,{op:'diffBases',head:first,query:second},signal)
      case 'forgePanel/localCommits': return invoke(request,session,{op:'localCommits',head:first,base:second},signal)
      case 'forgePanel/revisit': case 'forgePanel/refresh':
        rescans.dispatchEvent(new Event('refresh'))
        return ok()
      default: return unavailable()
    }
  }
  async function* open(endpoint, [session], signal, request) {
    if (endpoint === 'forgePanel/extensions' || endpoint === 'forgePanel/changeRequestStates') {
      yield endpoint === 'forgePanel/extensions' ? {lenses:[],maxAnnotationsPerFile:0} : {type:'baseline',states:[]}
      if (!signal.aborted) await new Promise(resolve=>signal.addEventListener('abort',resolve,{once:true}))
      return
    }
    if (endpoint !== 'forgePanel/follow') throw new Error(unavailable().error.message)
    let dirty = true, wake, previous
    const refresh = () => { dirty = true; wake?.() }
    const visible = () => { if (!document.hidden) refresh() }
    signal.addEventListener('abort',refresh,{once:true})
    rescans.addEventListener('refresh',refresh)
    window.addEventListener('focus',visible)
    document.addEventListener('visibilitychange',visible)
    // Coalesce refreshes while a read is in flight. Foreground external edits
    // also surface without requiring the user to close and reopen the panel.
    const timer = setInterval(visible,20000)
    try {
      while (!signal.aborted) {
        if (!dirty) await new Promise(resolve => { wake = resolve })
        wake = undefined
        if (signal.aborted) return
        dirty = false
        const result = await invoke(request,session,{op:'follow'},signal)
        if (signal.aborted) return
        if (!result.ok) throw new Error(result.error.message)
        const signature = JSON.stringify(result.value)
        if (signature !== previous) { previous = signature; yield result.value }
      }
    } finally {
      clearInterval(timer)
      signal.removeEventListener('abort',refresh)
      rescans.removeEventListener('refresh',refresh)
      document.removeEventListener('visibilitychange',visible)
      window.removeEventListener('focus',visible)
    }
  }
  window.NatsumForge = {call,open}
})()
