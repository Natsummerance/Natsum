import test from 'node:test';
import assert from 'node:assert/strict';
import {createServer} from 'node:http';
import {randomBytes} from 'node:crypto';
import {mkdtemp,rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {join} from 'node:path';
import {PocketGateway} from './dist/gateway.mjs';
import {DeviceRegistry} from './src/host/devices.ts';

test('Pocket preserves native pairing, gates the workspace and forwards trusted Natsum requests',async()=>{
 const home=await mkdtemp(join(tmpdir(),'natsum-pocket-test-'));
 const received=[];
 const upstream=createServer((req,res)=>{
  received.push({path:req.url,origin:req.headers.origin,host:req.headers.host,intent:req.headers['x-natsum-intent']});
  if(req.url==='/'){res.writeHead(200,{'Content-Type':'text/html'});res.end('<!doctype html><html><head></head><body>Natsum source fixture</body></html>');return;}
  if(req.url==='/stream'){
   res.writeHead(200,{'Content-Type':'application/x-ndjson'});res.write('{"kind":"text","text":"fixture"}\n');
   setTimeout(()=>res.end('{"kind":"done"}\n'),80);return;
  }
  res.writeHead(200,{'Content-Type':'application/json'});res.end('{"value":{"fixture":true}}');
 });
 await new Promise(resolve=>upstream.listen(0,'127.0.0.1',resolve));
 const target='http://127.0.0.1:'+upstream.address().port;
 const devices=new DeviceRegistry(home);
 const gateway=new PocketGateway({upstreamOrigin:()=>target,bindHost:'127.0.0.1',port:0,portAttempts:1,cookieMaxAgeDays:30,
  pairing:{ttlSeconds:600,maxAttempts:5,windowSeconds:60,lockoutSeconds:300},secret:randomBytes(32),rotateSecret:async()=>randomBytes(32),devices,version:'test'});
 try{
  await gateway.start();const origin='http://127.0.0.1:'+gateway.port;
  assert.equal((await fetch(origin+'/natsum-files/v1/workspace/info',{method:'POST'})).status,401);
  const navigation=await fetch(origin+'/',{headers:{Accept:'text/html'},redirect:'manual'});
  assert.equal(navigation.status,303);assert.equal(navigation.headers.get('Location'),'/pair');
  const code=gateway.pairing.code;
  assert.equal((await fetch(origin+'/pair',{method:'POST',headers:{Origin:'https://untrusted.invalid','Content-Type':'application/json'},body:JSON.stringify({code})})).status,403);
  const paired=await fetch(origin+'/pair',{method:'POST',headers:{Origin:origin,'Content-Type':'application/json'},body:JSON.stringify({code})});
  assert.equal(paired.status,204);const cookie=paired.headers.get('set-cookie').split(';')[0];
  assert.ok(paired.headers.get('set-cookie').includes('HttpOnly'));
  assert.equal((await fetch(origin+'/pair',{method:'POST',headers:{Origin:origin,'Content-Type':'application/json'},body:JSON.stringify({code})})).status,401,'pairing code is single-use');
  for(const route of ['/pocket/info','/inspector','/api/experimental-inspector'])assert.equal((await fetch(origin+route,{headers:{Cookie:cookie}})).status,404);
  const html=await fetch(origin+'/',{headers:{Cookie:cookie,Accept:'text/html'}}).then(r=>r.text());
  assert.match(html,/window\.__NATSUM_POCKET__=true/);assert.match(html,/Natsum Pocket/);
  const manifest=await fetch(origin+'/manifest.webmanifest').then(r=>r.json());assert.equal(manifest.name,'Natsum Pocket');
  const icon=await fetch(origin+'/icon-192.png');assert.equal(icon.status,200);assert.equal(icon.headers.get('content-type'),'image/png');
  const api=await fetch(origin+'/natsum-files/v1/natsum/approval',{method:'POST',headers:{Cookie:cookie,Origin:origin,'Content-Type':'application/json','X-Natsum-Intent':'1'},body:'{}'});
  assert.equal(api.status,200);assert.deepEqual(received.at(-1),{path:'/natsum-files/v1/natsum/approval',origin:target,host:new URL(target).host,intent:'1'});
  assert.equal((await fetch(origin+'/natsum-files/v1/natsum/approval',{method:'POST',headers:{Cookie:cookie,Origin:'https://untrusted.invalid'},body:'{}'})).status,403);
  const stream=await fetch(origin+'/stream',{headers:{Cookie:cookie}});assert.match(await stream.text(),/"kind":"done"/);
  assert.equal(devices.list().length,1);gateway.revokeDevice(devices.list()[0].id);
  assert.equal((await fetch(origin+'/natsum-files/v1/workspace/info',{method:'POST',headers:{Cookie:cookie}})).status,401);
 }finally{await gateway.close();await new Promise(resolve=>upstream.close(resolve));await rm(home,{recursive:true,force:true});}
});
