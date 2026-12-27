// This carrier scopes trusted, pinned first-party plugins. It is not a sandbox for user-supplied scripts.
export function createEnvironment(port,options={}) {
  const host=window, source=host.document, prefix=host.__NATSUM_BASE_PATH__||'/', base=new URL(prefix+'assets/dumps/',host.location.origin)
  const local=source.implementation.createHTMLDocument('')
  const language=()=>source.documentElement.lang||'zh-CN'
  local.documentElement.lang=language()
  const surfaces=new Map(), timers=new Set(), intervals=new Set(), animations=new Set()
  function syncTheme(){
    const dark=source.documentElement.matches('.dark,.theme-gloom-dark')
    const theme=dark?'dark':'light'
    local.documentElement.dataset.dsThemeSource=theme
    local.body.toggleAttribute('data-ds-dark-theme',dark)
    for(const [element,view] of surfaces){
      element.dataset.dsThemeSource=theme
      element.toggleAttribute('data-ds-dark-theme',dark)
      view.container.toggleAttribute('data-ds-dark-theme',dark)
    }
  }
  syncTheme()
  const themeObserver=new MutationObserver(syncTheme)
  themeObserver.observe(source.documentElement,{attributes:true,attributeFilter:['class']})
  const listeners=[], events=new EventTarget()
  let active,win,doc
  function owned(e){return e.composedPath?.().some(node=>surfaces.has(node))}
  function subscribe(type,fn,opts){
    if(!fn)return
    const global=['resize','focus','blur','visibilitychange','pagehide'].includes(type)
    const target=global ? (type==='visibilitychange'?source:host) : source
    const listener=e=>{if(global || owned(e)){if(typeof fn==='function')fn.call(win,e);else fn.handleEvent(e)}}
    listeners.push({type,fn,opts,target,listener});target.addEventListener(type,listener,opts)
  }
  function unsubscribe(type,fn,opts){
    for(let i=listeners.length-1;i>=0;i--){
      const l=listeners[i]
      if(l.type===type && l.fn===fn){l.target.removeEventListener(type,l.listener,l.opts);listeners.splice(i,1)}
    }
  }
  function storage(){
    const map=new Map()
    return {get length(){return map.size},key:i=>Array.from(map.keys())[i]??null,
      getItem:k=>map.get(String(k))??null,setItem:(k,v)=>map.set(String(k),String(v)),removeItem:k=>map.delete(String(k)),clear:()=>map.clear()}
  }
  const blocked=()=>{throw Error('该操作未接入 Natsum 插件宿主')}
  function Blocked(){blocked()}
  const navigator={get language(){return language()},get languages(){return [language()]},platform:host.navigator.platform,userAgent:host.navigator.userAgent,
    onLine:true,maxTouchPoints:host.navigator.maxTouchPoints,hardwareConcurrency:host.navigator.hardwareConcurrency}
  const time={
    setTimeout(fn,delay,...args){const id=host.setTimeout(()=>{timers.delete(id);fn(...args)},delay);timers.add(id);return id},
    clearTimeout(id){timers.delete(id);host.clearTimeout(id)},
    setInterval(fn,delay,...args){const id=host.setInterval(fn,delay,...args);intervals.add(id);return id},
    clearInterval(id){intervals.delete(id);host.clearInterval(id)},
    requestAnimationFrame(fn){const id=host.requestAnimationFrame(t=>{animations.delete(id);fn(t)});animations.add(id);return id},
    cancelAnimationFrame(id){animations.delete(id);host.cancelAnimationFrame(id)}
  }
  const own={document:null,location:base,history:{length:1,state:null,back(){},replaceState(){},pushState(){}},navigator,
    sessionStorage:storage(),localStorage:storage(),NatsumPort:port,NatsumNativeFetch:options.nativeFetch,
    WebSocket:Blocked,Worker:Blocked,SharedWorker:Blocked,EventSource:Blocked,WebTransport:Blocked,BroadcastChannel:Blocked,XMLHttpRequest:Blocked,
    indexedDB:undefined,caches:undefined,opener:null,open:()=>null,
    fetch:async()=>Response.json({error:{code:'natsum/unavailable',message:'请使用 Natsum 已接入的本地服务'}},{status:503}),
    addEventListener:subscribe,removeEventListener:unsubscribe,dispatchEvent:e=>events.dispatchEvent(e),
    getSelection:()=>active?.shadowRoot?.getSelection?.()??null,matchMedia:host.matchMedia.bind(host),...time}
  const safe=new Set(('Object Array ArrayBuffer Uint8Array Uint16Array Uint32Array Float32Array Float64Array DataView Date Promise Map Set WeakMap WeakSet WeakRef RegExp Symbol Number String Boolean BigInt Math JSON Reflect Proxy Error TypeError RangeError SyntaxError URL URLSearchParams Blob File FileReader Headers Request Response AbortController AbortSignal DOMException Event EventTarget CustomEvent MouseEvent KeyboardEvent InputEvent Node NodeFilter Element HTMLElement HTMLInputElement HTMLTextAreaElement HTMLButtonElement HTMLIFrameElement HTMLDivElement HTMLFormElement HTMLTemplateElement SVGElement DOMParser NamedNodeMap Document DocumentFragment ShadowRoot MutationObserver ResizeObserver IntersectionObserver CSS CSSStyleSheet Text TextDecoder TextEncoder ReadableStream WritableStream TransformStream MessageChannel MessagePort structuredClone console performance crypto Intl Image devicePixelRatio innerWidth innerHeight visualViewport screen speechSynthesis SpeechSynthesisUtterance getComputedStyle reportError').split(' '))
  win=new Proxy(own,{get:(target,key)=>{
    if(['window','self','globalThis','parent','top'].includes(key))return win
    if(key in target)return target[key]
    if(key==='getComputedStyle'||key==='reportError')return host[key]?.bind(host)
    return safe.has(key)?host[key]:undefined
  }})
  const all=selector=>[...surfaces.keys()].flatMap(node=>Array.from(node.shadowRoot?.querySelectorAll(selector)||[]))
  function body(){return surfaces.get(active)?.overlay || surfaces.values().next().value?.overlay || local.body}
  doc=new Proxy(local,{get(target,k){
    if(k==='baseURI'||k==='URL')return base.href
    if(k==='documentURI')return base.href
    if(k==='defaultView')return win
    if(k==='location')return base
    if(k==='body')return body()
    if(k==='head')return local.head
    if(k==='fonts'||k==='visibilityState'||k==='hidden')return source[k]
    if(k==='activeElement')return active?.shadowRoot?.activeElement || local.body
    if(k==='addEventListener')return subscribe
    if(k==='removeEventListener')return unsubscribe
    if(k==='getSelection')return own.getSelection
    if(k==='hasFocus')return ()=>!!active?.shadowRoot?.activeElement
    if(k==='getElementById')return id=>local.getElementById(id)||all('#'+CSS.escape(id))[0]||null
    if(k==='querySelectorAll')return q=>[...local.querySelectorAll(q),...all(q)]
    if(k==='querySelector')return q=>local.querySelector(q)||all(q)[0]||null
    if(k==='createElement'||k==='createElementNS'||k==='createTextNode'||k==='createDocumentFragment'||k==='createRange')return source[k].bind(source)
    if(k==='elementsFromPoint')return (x,y)=>active?.shadowRoot?.elementsFromPoint?.(x,y)?.filter(e=>e.getRootNode()===active.shadowRoot)||[]
    if(['write','writeln','open','close','execCommand'].includes(k))return blocked
    const value=Reflect.get(target,k,target);return typeof value==='function'?value.bind(target):value
  }})
  own.document=doc
  // Mirror managed style metadata to ShadowRoots. Component styles never enter Gloom's document head.
  let sheets=[],icons=[]
  const sheetsByNode=new WeakMap()
  function updateStyles(){
    sheets=Array.from(local.head.querySelectorAll('style'),style=>{
      const css=style.textContent
      const prev=sheetsByNode.get(style)
      if(prev?.css===css)return prev.sheet
      const sheet=new CSSStyleSheet()
      sheet.replaceSync(css.replace(/:root\b/g,':host').replace(/\bhtml(?=\[data-ds|[.\s,{])/g,':host'))
      sheetsByNode.set(style,{css,sheet});return sheet
    })
    icons=[...local.body.querySelectorAll('svg:has(symbol)')]
    for(const [host,view] of surfaces){host.shadowRoot.adoptedStyleSheets=sheets
      if(icons.length&&!view.icons.firstChild)view.icons.replaceChildren(...icons.map(s=>s.cloneNode(true)))}
  }
  const observer=new MutationObserver(updateStyles);observer.observe(local.head,{subtree:true,childList:true,characterData:true});observer.observe(local.body,{childList:true})
  function surface(element){
    const root=element.shadowRoot||element.attachShadow({mode:'open'})
    root.replaceChildren()
    const baseStyle=source.createElement('style');baseStyle.textContent=':host{display:block;min-width:0;color-scheme:inherit;color:inherit;font:inherit} [data-natsum-dumps-body]{position:relative;min-height:0;max-width:100%;height:100%}'
    const icons=source.createElement('div');icons.hidden=true
    const container=source.createElement('div');container.setAttribute('data-natsum-dumps-body','')
    const overlay=source.createElement('div');overlay.setAttribute('data-natsum-dumps-overlay','')
    root.append(baseStyle,icons,container,overlay);surfaces.set(element,{container,overlay,icons});syncTheme();updateStyles()
    const activate=()=>{active=element}
    const checkLink=e=>{const a=e.composedPath().find(item=>item?.matches?.('a[href]'));if(a&&!a.getAttribute('href').startsWith('#'))e.preventDefault()}
    root.addEventListener('click',checkLink,true)
    root.addEventListener('pointerdown',activate,true);root.addEventListener('focusin',activate,true)
    return {container,dispose(){root.removeEventListener('click',checkLink,true);root.removeEventListener('pointerdown',activate,true);root.removeEventListener('focusin',activate,true);surfaces.delete(element);if(active===element)active=undefined;root.replaceChildren()}}
  }
  return {globals:win,document:doc,surface,dispose(){
    port.close();observer.disconnect();themeObserver.disconnect()
    for(const l of listeners)l.target.removeEventListener(l.type,l.listener,l.opts)
    for(const id of timers)host.clearTimeout(id);for(const id of intervals)host.clearInterval(id);for(const id of animations)host.cancelAnimationFrame(id)
    surfaces.clear()
  }}
}
