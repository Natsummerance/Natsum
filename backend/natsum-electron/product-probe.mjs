// Engineering probe loaded only by the actual product bootstrap with a private
// temporary NativeServer. It never replaces the original Main/window/Host.
import {app,BrowserWindow,MessageChannelMain,session} from 'electron';
import {writeFile,readFile} from 'node:fs/promises';
import {join} from 'node:path';
import {strict as assert} from 'node:assert';
import {natsumOriginalRuntimeTopology} from './original-runtime-ports.mjs';
import {ChannelClient,MessagePortProtocol,ProxyChannel,wrapElectronPort,HostMessageTypes,serviceDescriptors} from './dist/upstream-host.mjs';
const directory=process.env.NATSUM_ELECTRON_OWNER_FIXTURE;
const owner=globalThis[Symbol.for('natsum.electron.private-owner')];
if(!directory||!owner?.context.workspace.includes('natsum-native-services-'))throw Error('A temporary isolated NativeServer is required by the product probe');
const errors=[],loadErrors=[],hosts=[],externalRequests=[],networkErrors=[];
app.on('browser-window-created',(_event,window)=>{
 window.webContents.on('preload-error',(_event,_path,error)=>errors.push(String(error)));
 window.webContents.on('did-fail-load',(_event,code,message,url)=>loadErrors.push({code,message,url}));
});
const wait=async callback=>{
 const end=Date.now()+25000;let last;
 while(Date.now()<end){last=await callback();if(last)return last;await new Promise(resolve=>setTimeout(resolve,50));}
 throw Error('Original product startup timed out '+JSON.stringify({errors,loadErrors,windows:BrowserWindow.getAllWindows().map(w=>({url:w.webContents.getURL(),visible:w.isVisible()})),topology:natsumOriginalRuntimeTopology().readyHosts}));
};
void app.whenReady().then(async()=>{
 session.defaultSession.webRequest.onErrorOccurred(details=>networkErrors.push({url:details.url,error:details.error}));
 session.defaultSession.webRequest.onBeforeRequest({urls:['http://*/*','https://*/*','ws://*/*','wss://*/*']},(request,callback)=>{
  const external=new URL(request.url).origin!==owner.context.origin;
  if(external)externalRequests.push(request.url);
  callback({cancel:external});
 });
 try{
  const window=await wait(()=>BrowserWindow.getAllWindows().find(w=>w.webContents.getURL().startsWith(owner.context.origin+'/assets/electron/natsum.html')));
  const rendered=await wait(async()=>{try{return await window.webContents.executeJavaScript('document.getElementById("root")?.childElementCount>0')}catch{return false;}});
  const bridge=await window.webContents.executeJavaScript('({gloom:typeof window.gloom,node:typeof window.require,desktop:window.__NATSUM_MAC_DESKTOP__})');
  assert.equal(bridge.gloom,'object');assert.equal(bridge.node,'undefined');assert.equal(bridge.desktop,true);assert.equal(window.isVisible(),false);
  const locale=await window.webContents.executeJavaScript('window.gloom.getSystemLocale()');
  const activity=await window.webContents.executeJavaScript('window.gloom.getDesktopSessionActivity()');
  await wait(async()=>window.webContents.executeJavaScript(`(()=>{
   const skip=[...document.querySelectorAll('button')].find(button=>button.textContent?.trim()==='跳过');
   if(skip){skip.click();return false;}
   return !!document.querySelector('[contenteditable="true"]')&&!document.querySelector('.natsum-wait')&&!document.body.innerText.includes('本机工作区服务未就绪');
  })()`));
  const nativeApi=await window.webContents.executeJavaScript(`Promise.all(['models','settings','gloom'].map(async name=>{const response=await fetch('/natsum-files/v1/natsum/'+name,{method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify(name==='gloom'?{service:'runtime',method:'describe',args:[]}:{} )});return {name,status:response.status}}))`);
  assert(nativeApi.every(row=>row.status===200));
  await writeFile(join(directory,'renderer-ready.json'),JSON.stringify({runtimeConnected:true,nativeApi})+'\n');
  await wait(()=>natsumOriginalRuntimeTopology().readyHosts===1);
  const host=natsumOriginalRuntimeTopology().windowHosts[0];hosts.push(host);
  const {port1,port2}=new MessageChannelMain();
  const protocol=new MessagePortProtocol(wrapElectronPort(port1)),client=new ChannelClient(protocol);
  host.postMessage({type:HostMessageTypes.AttachServicePort,requestId:'product-probe',attachmentId:'product-probe',clientMode:'desktop-continuous',scope:{kind:'local'}},[port2]);
  const project=ProxyChannel.toService(client.getChannel(serviceDescriptors.IProjectService.channelName));
  const projects=await project.readProjects();
  const genUi=ProxyChannel.toService(client.getChannel(serviceDescriptors.IGenUiService.channelName));
  const target={workspacePath:owner.context.workspace,sessionId:'main-product-probe',path:join(owner.context.workspace,'.gloom/gen-ui/product-probe.html')};
  const state=await genUi.getState(target);
  const handle=await genUi.prepareSandbox({...target,ownerWebContentsId:window.webContents.id,instanceKey:'main-probe',html:'<p id="main-proof">Actual original Main sandbox</p>'});
  const attached=new Promise(resolve=>window.webContents.once('did-attach-webview',(_event,guest)=>resolve(guest)));
  await window.webContents.executeJavaScript(`(()=>{const view=document.createElement('webview');view.src=${JSON.stringify(handle.shellUrl)};view.partition=${JSON.stringify(handle.partition)};view.style.cssText='position:absolute;left:-10000px;width:400px;height:300px';document.body.appendChild(view)})()`);
  const guest=await attached;
  const originalSandbox=await wait(async()=>{
   const frame=guest.mainFrame.frames.find(frame=>frame.url.startsWith('gloom-sandbox://plugin-'));
   if(!frame)return false;
   try{return await frame.executeJavaScript('document.getElementById("main-proof")?.textContent==="Actual original Main sandbox"')}catch{return false;}
  });
  const extensions=ProxyChannel.toService(client.getChannel(serviceDescriptors.IExtensionsService.channelName));
  const logs=await extensions.getLogs({});assert(Array.isArray(logs.entries));
  let browserProof;
  if(process.env.NATSUM_ELECTRON_BROWSER_PROBE==='1'){
   browserProof=await wait(async()=>{
    // Observe the original directory DOM, rather than retry an unavailable
    // navigation or invent a task that its actual owner has not projected yet.
    try{
     const target=JSON.parse(await readFile(join(directory,'navigation-target.json'),'utf8'));
     const hydrated=await window.webContents.executeJavaScript(`([...document.querySelectorAll('[data-task-item-key]')].some(row=>row.getAttribute('data-task-item-key')?.includes(${JSON.stringify(target.sessionId)})))`);
     if(hydrated)await writeFile(join(directory,'navigation-ready.json'),JSON.stringify(target)+'\n');
    }catch{}
    try{return JSON.parse(await readFile(join(directory,'browser-result.json'),'utf8'))}catch{return false;}
   });
   if(browserProof.error){
    const rendererState=await window.webContents.executeJavaScript(`(async()=>({text:document.body.innerText.slice(0,700),browserTabs:document.querySelectorAll('[data-browser-use-tab-id]').length,webviews:document.querySelectorAll('webview').length,api:await Promise.all(['models','settings','gloom'].map(async name=>{try{const response=await fetch('/natsum-files/v1/natsum/'+name,{method:'POST',headers:{'Content-Type':'application/json','X-Natsum-Intent':'1'},body:JSON.stringify(name==='gloom'?{service:'runtime',method:'describe',args:[]}:{} )});const body=await response.json();return {name,status:response.status,error:body.error,keys:Object.keys(body.value??{}),...(name==='models'?{models:body.value?.models}:{})}}catch(error){return {name,error:String(error)}}}))}))()`);
    throw Error(browserProof.error+' Renderer state: '+JSON.stringify(rendererState));
   }
   assert.equal(browserProof.originalBrowserGuest,true);
  }
  assert.equal(state,null);assert(Array.isArray(projects));assert.deepEqual(errors,[]);
  // The original first-run coding-plan hook is still separately tracked. This
  // fixture explicitly blocks its Deek publication GET before delivery; no
  // unknown/external origin or real website is allowed to be contacted.
  assert(externalRequests.every(value=>{const url=new URL(value);return url.origin==='https://ai.iphone5.cn'&&url.pathname==='/api/v1/client/configs';}));
  await writeFile(join(directory,'product-result.json'),JSON.stringify({productBootstrapRuntimeVerified:true,runtimeConnected:true,nativeApi,originalMain:true,originalPreload:true,originalWindowHost:true,rendererRendered:rendered,hidden:true,bridge,locale,activity,canonicalProjectChannel:true,originalGenUiStateChannel:true,originalMainSandboxRendered:originalSandbox,originalSupervisorLogs:true,...(browserProof?{browserProof}:{}),readyHosts:1,preloadErrors:errors,blockedExternalPublicationRequests:externalRequests,externalBrowserRequestsDelivered:0,canonicalOwnerStopped:false})+'\n');
  await window.webContents.executeJavaScript(`window.gloomPluginSandbox.disposeSandbox(${JSON.stringify(handle.sandboxId)},${handle.initId})`);
  client.dispose();port1.close();app.quit();
 }catch(error){await writeFile(join(directory,'failure.json'),JSON.stringify({error:String(error),stack:error.stack,errors,loadErrors,externalRequests,networkErrors:networkErrors.slice(-12)})+'\n');app.exit(1);}
});
