// Real paired gateway + original proxy, source compiled in a private temporary directory.
import test from 'node:test';
import assert from 'node:assert/strict';
import {createServer,request} from 'node:http';
import {createRequire} from 'node:module';
import {fileURLToPath,pathToFileURL} from 'node:url';
import {randomBytes} from 'node:crypto';
import {mkdtemp,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {DeviceRegistry} from './src/host/devices.ts';

test('nativeFetch streams raw upload/HTML response through the paired Pocket without PWA mutation',async(t)=>{
 const temp=await mkdtemp(join(tmpdir(),'natsum-pocket-native-fetch-'));
 t.after(()=>rm(temp,{recursive:true,force:true}));
 const require=createRequire(new URL('../../frontend/gloom-app/package.json',import.meta.url));
 await require('esbuild').build({entryPoints:[fileURLToPath(new URL('./src/host/gateway.ts',import.meta.url))],outfile:join(temp,'gateway.mjs'),
  bundle:true,platform:'node',format:'esm',target:'node24',
  banner:{js:'import {createRequire as pocketRequire} from "node:module";import{fileURLToPath as pocketPath}from"node:url";import{dirname as pocketDir}from"node:path";const require=pocketRequire(import.meta.url),__filename=pocketPath(import.meta.url),__dirname=pocketDir(__filename);'}});
 const {PocketGateway}=await import(pathToFileURL(join(temp,'gateway.mjs')).href);
 const firstUpload=Promise.withResolvers(),firstResponse=Promise.withResolvers(),complete=Promise.withResolvers();
 const original={first:Buffer.from([80,75,0,255]),last:Buffer.from('final raw bytes')};let received=Buffer.alloc(0),upstreamHeaders;
 const upstream=createServer((req,res)=>{
  upstreamHeaders=req.headers;
  assert.equal(req.url,'/natsum-files/v1/natsum/nativeFetch');
  req.on('data',chunk=>{received=Buffer.concat([received,chunk]);if(!res.headersSent){res.writeHead(202,{'Content-Type':'text/html','X-Original-Native':'yes'});res.write('<article>raw-start');firstUpload.resolve();}});
  req.on('end',()=>res.end('raw-end</article>'));
 });
 await new Promise(resolve=>upstream.listen(0,'127.0.0.1',resolve));const target='http://127.0.0.1:'+upstream.address().port;
 const gateway=new PocketGateway({upstreamOrigin:()=>target,bindHost:'127.0.0.1',port:0,portAttempts:1,cookieMaxAgeDays:30,
  pairing:{ttlSeconds:600,maxAttempts:5,windowSeconds:60,lockoutSeconds:300},secret:randomBytes(32),rotateSecret:async()=>randomBytes(32),devices:new DeviceRegistry(temp),version:'fixture'});
 let outgoing;
 try{
  await gateway.start();const origin='http://127.0.0.1:'+gateway.port;
  const pair=await fetch(origin+'/pair',{method:'POST',headers:{Origin:origin,'Content-Type':'application/json'},body:JSON.stringify({code:gateway.pairing.code})});
  assert.equal(pair.status,204);const cookie=pair.headers.get('set-cookie').split(';')[0];
  outgoing=request(origin+'/natsum-files/v1/natsum/nativeFetch',{method:'POST',headers:{Cookie:cookie,Origin:origin,
   'X-Natsum-Local-Capability':'untrusted','X-Natsum-Remote-Auth':'untrusted','X-Natsum-Client-Mode':'desktop-continuous',
   'Content-Type':'application/octet-stream','Content-Length':original.first.length+original.last.length,'X-Natsum-Intent':'1','X-Natsum-Executor':'dsh',
   'X-Natsum-Workspace':encodeURIComponent('/fixture/工作区'),'X-Natsum-Native-Session':'frozen-session','X-Natsum-Native-Route':encodeURIComponent('api/dumps-chat-import/archive?workspaceId=fixture'),'X-Natsum-Native-Method':'POST'}},res=>{
    const chunks=[];assert.equal(res.statusCode,202);assert.equal(res.headers['x-original-native'],'yes');
    res.on('data',chunk=>{chunks.push(chunk);firstResponse.resolve();});res.on('end',()=>complete.resolve(Buffer.concat(chunks)));res.on('error',error=>complete.reject(error));
   });
  outgoing.on('error',error=>{firstUpload.reject(error);firstResponse.reject(error);complete.reject(error);});outgoing.write(original.first);
  // Both directions must progress before the request is complete; a whole-body buffer deadlocks this handshake.
  await Promise.all([firstUpload.promise,firstResponse.promise,Promise.resolve()]);
  outgoing.end(original.last);assert.equal((await complete.promise).toString(),'<article>raw-startraw-end</article>');
  assert.deepEqual(received,Buffer.concat([original.first,original.last]));assert.equal(upstreamHeaders.origin,target);
  assert.equal(upstreamHeaders.host,new URL(target).host);assert.equal(upstreamHeaders['x-natsum-intent'],'1');assert.equal(upstreamHeaders['x-natsum-executor'],'dsh');
  assert.equal(upstreamHeaders['x-natsum-native-session'],'frozen-session');assert.equal(decodeURIComponent(upstreamHeaders['x-natsum-native-route']),'api/dumps-chat-import/archive?workspaceId=fixture');
  assert.equal(decodeURIComponent(upstreamHeaders['x-natsum-workspace']),'/fixture/工作区');
  assert.equal(upstreamHeaders['x-natsum-client-mode'],'web-remote-replayable');
  assert.equal(upstreamHeaders['x-natsum-local-capability'],undefined);
  assert.equal(upstreamHeaders['x-natsum-remote-auth'],undefined);
 }finally{outgoing?.destroy();await gateway.close();upstream.closeAllConnections();await new Promise(resolve=>upstream.close(resolve));await rm(temp,{recursive:true,force:true});}
});
