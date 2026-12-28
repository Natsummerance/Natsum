"""Drive an installed Natsum Pocket client on a private loopback fixture.

No system node, chisel, website account or paid APIs. The WebSocket endpoint
uses the app's own ws package. The device must recover after socket loss.
"""
import json
import os
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import secrets
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace
from uuid import uuid4


RELAY=r"""
const {WebSocketServer}=require('ws');
const assert=require('node:assert/strict');
const server=new WebSocketServer({host:'127.0.0.1',port:0});
server.on('listening',()=>console.log(server.address().port));
let count=0;
const timer=setTimeout(()=>process.exit(3),22000);
server.on('connection',(ws,request)=>{
 const id=++count;
 let ready=false,body='',status;
 const send=msg=>ws.send(JSON.stringify(msg));
 ws.on('message',(data,binary)=>{
  if(!ready){
   if(binary||!request.url.endsWith('/'+data.toString().split(':')[0]))process.exit(4);
   ready=true;
   send({op:'ready'});
   send({op:'request',id,method:'POST',path:'/natsum-files/v1/workspace/info',
         headers:{'content-type':'application/json','content-length':'2','x-natsum-intent':'1'}});
   const part=text=>{
    const bytes=Buffer.alloc(4+text.length);bytes.writeUInt32BE(id);bytes.write(text,4);
    ws.send(bytes);
   };
   // Force a split POST on the recovered connection.
   if(id===1)part('{}');
   else {
    part('{');
    setTimeout(()=>{part('}');send({op:'end',id});},125);
    return;
   }
   send({op:'end',id});return;
  }
  if(binary){
   assert.equal(data.readUInt32BE(),id);
   body+=data.subarray(4).toString();
   send({op:'ack',id});return;
  }
  const row=JSON.parse(data);
  if(row.op==='ping')send({op:'pong'});
  if(row.op==='headers')status=row.status;
  if(row.op==='error'){
   console.error('Desktop request failed', {connection:id,status,bytes:body.length});
   process.exit(5);
  }
  if(row.op==='end'){
   assert.equal(status,200);
   assert.equal(JSON.parse(body).value.root,'fixture');
   if(id===1)ws.terminate();
   else {console.log('recovered');clearTimeout(timer);}
  }
 });
});
"""


def verify(code,node,home):
    sys.path.insert(0,str(code/'backend/natsum-service'))
    os.environ.update(NATSUM_NODE=str(node),NATSUM_DATA_ROOT=str(home))
    from remote import RemoteBinding

    identity=uuid4().hex
    auth=identity+':'+secrets.token_urlsafe(32)
    grant={'deviceId':identity,'transport':'natsum-pocket-v1','auth':auth,'revision':1}
    account={'user':{'id':7171,'role':'member','username':'temporary'},'csrf':'fixture','site_cookie':'fixture'}
    revoked=[]
    hits=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_POST(self):
            assert self.path=='/natsum-files/v1/workspace/info'
            assert self.headers['Origin']=='http://127.0.0.1:'+str(self.server.server_port)
            assert self.headers['x-natsum-client-mode']=='web-remote-replayable'
            assert binding.authorize(self.headers['x-natsum-remote-auth'])
            # Match the desktop JSON endpoint. Closing an HTTP/1.0 connection
            # with an unread POST body can reset it before the relay sees EOF.
            assert not self.headers.get('Transfer-Encoding')
            assert self.headers.get_all('Content-Length')==['2']
            assert self.rfile.read(2)==b'{}'
            hits.append(self.path)
            payload=b'{"value":{"root":"fixture"}}'
            self.send_response(200)
            self.send_header('content-type','application/json')
            self.send_header('content-length',str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

    def register(method,path,data,**_):
        assert method=='POST'
        if path.endswith('/disable'):
            revoked.append(path)
            return {},{}
        assert path=='/api/harness/devices/register' and data['transport']=='natsum-pocket-v1'
        assert data['installId']==install and data['localPort']==http.server_port
        return grant,{}

    with ThreadingHTTPServer(('127.0.0.1',0),Handler) as http,subprocess.Popen(
            [node,'-e',RELAY],cwd=code,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,text=True) as ws:
        assert http.server_name
        http.data_root=home
        thread=threading.Thread(target=http.serve_forever,daemon=True)
        thread.start()
        binding=RemoteBinding(http)
        try:
            install=binding._install_id()
            port=int(ws.stdout.readline())
            site=SimpleNamespace(origin=lambda:'http://127.0.0.1:'+str(port),
                                 _get=lambda token:account if token=='ok' else None,_request=register)
            binding.call({'op':'selection','provider':'DeekSuck'},site,'ok')
            recovered=ws.stdout.readline().strip()
            assert recovered=='recovered',(ws.poll(),len(hits),binding.state(site,'ok').get('reason'))
            assert binding.state(site,'ok')['online'] and len(hits)==2
            binding.call({'op':'selection','provider':'oMLX'},site,'ok')
            assert not binding.authorize(auth)
            assert revoked==['/api/harness/devices/'+identity+'/disable']
        finally:
            binding.stop(revoke=True)
            http.shutdown()
            thread.join()
            if ws.poll() is None:ws.terminate()
    print('Packaged Pocket',sys.platform,'registered, replied, reconnected, revoked',flush=True)


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='natsum-device-') as directory:
        verify(Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve(),Path(directory).resolve())
