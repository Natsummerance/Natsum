import {build} from 'esbuild';
import {test} from 'node:test';
import assert from 'node:assert/strict';
const file=new URL('./natsum-native-platform.ts',import.meta.url).pathname;
const bundled=await build({entryPoints:[file],bundle:true,platform:'node',format:'esm',write:false,plugins:[{name:'fixture',setup(b){
 b.onResolve({filter:/^@gloom\/shared$/},()=>({path:'shared',namespace:'fixture'}));
 b.onResolve({filter:/^\.\/natsum-chat\.js$/},()=>({path:'backend',namespace:'fixture'}));
 b.onLoad({filter:/.*/,namespace:'fixture'},args=>({contents:args.path==='shared'?'export const resolveLocaleFromLanguageTag=x=>x.startsWith("zh")?"zh-CN":"en-US";':'export const localValue=(action,params)=>globalThis.fixtureBackend(action,JSON.parse(JSON.stringify(params)));',loader:'js'}));
}}]});
const {createNatsumNativePlatform}=await import('data:text/javascript;base64,'+Buffer.from(bundled.outputFiles[0].text).toString('base64'));
function setup(port){
 const eventTarget=new EventTarget();eventTarget.location={href:'http://127.0.0.1:1/'};eventTarget.__NATSUM_NATIVE_PORT__=port;
 globalThis.window=eventTarget;globalThis.fixtureBackend=async()=>{throw Error('unexpected backend call')};
 const calls=[];const base={openExternal:url=>calls.push(url),openInFileManager:path=>Promise.resolve({success:path==='known'}),getDeviceId:()=> 'web-device'};
 return {platform:createNatsumNativePlatform(base),calls};
}
test('Pocket preserves existing external host port and refuses unavailable desktop picker',async()=>{
 const {platform,calls}=setup();platform.openExternal('https://example.invalid/');assert.deepEqual(calls,['https://example.invalid/']);
 assert.equal(platform.selectDirectories,undefined);assert.equal(platform.canSelectFilePath,false);
 await assert.rejects(platform.selectFile(),/未提供/);assert.deepEqual(await platform.getUpdateState(),{kind:'idle',enabled:false});
 await assert.rejects(platform.downloadUpdate(),/未提供/);
});
test('Native binary save/PDF bytes and original request are preserved',async()=>{
 const recorded=[];const {platform}=setup({async invoke(method,args){recorded.push({method,args});return method==='printPageToPdf'?{success:true,dataBase64:'JVBERg=='}:{success:true,path:'/fixture/output'};}});
 const bytes=new Uint8Array([0,1,128,255]);const result=await platform.saveFile({data:bytes.buffer,suggestedName:'fixture.bin'});
 assert.equal(result.path,'/fixture/output');assert.equal(recorded[0].args[0].dataBase64,'AAGA/w==');assert.deepEqual([...bytes],[0,1,128,255]);
 assert.deepEqual([...new Uint8Array((await platform.printPageToPdf()).data)],[37,80,68,70]);
});
test('Native events deliver payload once and disposer removes subscription',()=>{
 const {platform}=setup({invoke:async()=>null});let received=[];const dispose=platform.onDesktopZoomLevelChanged(value=>received.push(value));
 window.dispatchEvent(new CustomEvent('natsum:native-event',{detail:{name:'onDesktopZoomLevelChanged',value:{zoomLevel:2}}}));dispose();
 window.dispatchEvent(new CustomEvent('natsum:native-event',{detail:{name:'onDesktopZoomLevelChanged',value:{zoomLevel:3}}}));
 assert.deepEqual(received,[{zoomLevel:2}]);
});
test('Owned artifact bytes reach existing backend schema and activity is queried',async()=>{
 const {platform}=setup();let recorded=[];globalThis.fixtureBackend=async(action,params)=>{recorded.push({action,params});return {localPath:'/fixture/artifact'};};
 await platform.materializeWorkflowArtifactFile({runId:'r',artifactId:'a',version:1,fileName:'x',bytes:new Uint8Array([1,2])});
 assert.equal(recorded[0].params.args[0].dataBase64,'AQI=');assert.equal('bytes' in recorded[0].params.args[0],false);
 await platform.getDesktopSessionActivity();assert.equal(recorded[1].params.method,'getDesktopSessionActivity');
});
