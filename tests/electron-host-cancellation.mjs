import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {createRequire} from 'node:module';
import test from 'node:test';
import {attachNatsumBrowserExecutor} from '../backend/natsum-electron/host-browser-executor.mjs';
import {encodeServiceWire,decodeServiceWire} from '../backend/natsum-core/src/service-wire.mjs';

const require=createRequire(new URL('../frontend/gloom-app/package.json',import.meta.url));
const {transform}=require('esbuild');
const source=await readFile(new URL('../frontend/gloom-app/packages/desktop/src/app-control-navigation/hostBridge.ts',import.meta.url),'utf8');
const compiled=await transform(source,{loader:'ts',format:'esm'});
const {createAppControlNavigationBridge}=await import('data:text/javascript;base64,'+Buffer.from(compiled.code).toString('base64'));

test('Host cancellation reaches the original pending navigation without blocking the poll',async()=>{
 const packets=[],responses=[],errors=[];
 let cursor=0,rows=[],responded,registration;
 const done=new Promise(resolve=>{responded=resolve;});
 const lease={hostId:undefined,leaseId:'owned-lease'};
 const owner={async requestPrivate(method,[params]){
  if(method==='browser.register'){registration=params;lease.hostId=params.hostId;return lease;}
  if(method==='browser.unregister')return {closed:true};
  if(method==='browser.respond'){responses.push(params);if(params.id==='cancel-control')responded();return {accepted:true};}
  assert.equal(method,'browser.poll');
  const requests=rows;rows=[];cursor+=requests.length;
  return {requests,cursor};
 }};
 const navigation=createAppControlNavigationBridge({post(packet){
  packets.push(packet);
  if(packet.type==='app-navigation-open')rows.push({id:'cancel-control',method:'host.cancel',params:{requestId:'pending-navigation'}});
 }});
 const attachment=attachNatsumBrowserExecutor({owner,workspace:'/owned/workspace',
  executor:{list:async()=>[],execute:async()=>({ok:true})},
  hostCallbacks:{'appControl.openSession':(params,context)=>navigation.openSession({...params,binding:{signal:context.signal,assertCurrent:context.assertCurrent}})},
  onError:error=>errors.push(error)});
 try{
  await attachment.ready;
  assert.deepEqual(registration.ports,['list','execute','appControl.openSession']);
  rows.push({id:'pending-navigation',method:'appControl.openSession',params:{session:{workspacePath:'/owned/workspace',sessionId:'owned-session'}}});
  await Promise.race([done,new Promise((_,reject)=>{const timer=setTimeout(()=>reject(Error('Original navigation cancellation was blocked')),1500);timer.unref();})]);
  const opening=packets.find(packet=>packet.type==='app-navigation-open');
  assert.ok(opening);
  assert.ok(packets.some(packet=>packet.type==='app-navigation-cancel'&&packet.requestId===opening.requestId));
  navigation.receive({requestId:opening.requestId,result:{status:'opened'}});
  assert.deepEqual(responses.find(row=>row.id==='cancel-control').result,{cancelled:true});
  assert.ok(!responses.some(row=>row.id==='pending-navigation'&&row.result?.status==='opened'));
 }finally{await attachment.dispose();navigation.dispose();}
 assert.deepEqual(errors,[]);
});

test('physical Host preserves nested binary results through the canonical service codec',async()=>{
 let rows=[],cursor=0,resolveResult;
 const result=new Promise(resolve=>{resolveResult=resolve;});
 const owner={async requestPrivate(method,[params]){
  if(method==='browser.register')return {hostId:params.hostId,leaseId:'binary-lease'};
  if(method==='browser.unregister')return {closed:true};
  if(method==='browser.respond'){resolveResult(params);return {accepted:true};}
  const requests=rows;rows=[];cursor+=requests.length;return {requests,cursor};
 }};
 const attachment=attachNatsumBrowserExecutor({owner,workspace:'/owned/workspace',
  executor:{list:async()=>[],execute:async params=>{assert.ok(params.command.bytes instanceof Uint8Array);return {bytes:params.command.bytes};}}});
 try{
  await attachment.ready;
  rows.push({id:'binary-request',method:'execute',params:encodeServiceWire({requestId:'owned-binary',command:{bytes:new Uint8Array([0,128,255])}})});
  const response=await result;
  assert.deepEqual(decodeServiceWire(response.result).bytes,new Uint8Array([0,128,255]));
 }finally{await attachment.dispose();}
});
