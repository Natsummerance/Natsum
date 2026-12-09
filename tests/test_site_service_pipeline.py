"""Original Node owners -> real Natsum HTTP -> real DeekSuck source owners.

Only isolated synthetic accounts, publications and files are used. No model,
installed application profile or user conversation is opened.
"""
import hashlib
import io
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'backend/natsum-service'))
sys.path.insert(0,str(ROOT.parent/'deeksuck'))
import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from types import SimpleNamespace
from backend.core import CoreError
from backend.harness_feedback import register_harness_feedback_routes
from backend.harness_client_publication import register_harness_client_routes
from backend.harness_share import register_harness_share_routes
from backend.body_limit import BodyLimit
from deeksuck_auth import DeekSuckBridge,LOCAL_COOKIE,SITE_COOKIE
from history import History
from local_services import parse_endpoint
from service import Server,Workspace


class SiteServicePipeline(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-site-pipeline-')
        self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        app=FastAPI()
        app.add_middleware(BodyLimit)
        @app.exception_handler(CoreError)
        async def error(request,value):
            return JSONResponse({'error':{'code':value.code,'message':str(value)}},status_code=value.status)
        async def member(request,admin=False):
            value=request.cookies.get(SITE_COOKIE)
            if value not in ('synthetic-site-1','synthetic-site-2','synthetic-site-10'):
                raise CoreError('Synthetic login required',401,'unauthorized')
            uid=int(value.rsplit('-',1)[1])
            if admin and uid!=10:raise CoreError('Synthetic admin required',403,'forbidden')
            if request.method!='GET' and request.headers.get('x-csrf-token')!='synthetic-csrf':
                raise CoreError('Synthetic CSRF rejected',403,'csrf_failed')
            return {'csrf':'synthetic-csrf'},{'id':uid,'username':'synthetic-'+str(uid)}
        listener=socket.socket();listener.bind(('127.0.0.1',0));listener.listen()
        site='http://127.0.0.1:'+str(listener.getsockname()[1])
        gateway=SimpleNamespace(state=self.root/'site',member=member)
        register_harness_feedback_routes(app,gateway)
        register_harness_client_routes(app,gateway,origin=site)
        register_harness_share_routes(app,gateway,origin=site)
        web=uvicorn.Server(uvicorn.Config(app,log_level='critical',access_log=False))
        thread=threading.Thread(target=web.run,kwargs={'sockets':[listener]},daemon=True);thread.start()
        def close_web():web.should_exit=True;thread.join(4);listener.close()
        self.addCleanup(close_web)
        until=time.monotonic()+5
        while not web.started:
            if time.monotonic()>until:raise RuntimeError('Synthetic website did not start')
            time.sleep(.01)
        bridge=DeekSuckBridge(listener.getsockname()[1]);bridge.target=lambda:parse_endpoint(site)
        workspace=self.root/'workspace';workspace.mkdir()
        self.server=Server(0,Workspace(str(workspace)),'http://127.0.0.1:5199',deeksuck=bridge)
        self.server.origin='http://'+self.server.expected_host
        self.server.frontend=Workspace(str(workspace))
        self.server.data_root=str(self.root/'profile')
        self.server.history=History(str(self.root/'profile/history.sqlite'),str(workspace),None)
        self.tokens={uid:bridge._store('synthetic-site-'+str(uid),{'id':uid,'role':'member','username':'synthetic-'+str(uid),'enabled':True},'synthetic-csrf',None) for uid in (1,2)}
        self.server.account_token=self.tokens[1]
        host=threading.Thread(target=self.server.serve_forever,daemon=True);host.start()
        def close_host():
            if self.server.local_features:self.server.local_features.close()
            self.server.shutdown();self.server.server_close();host.join(2)
            self.server.history.close();self.server.workspace.close();self.server.frontend.close()
        self.addCleanup(close_host)
        self.client=httpx.Client(base_url=self.server.origin,timeout=30)
        self.addCleanup(self.client.close)
        self.site=httpx.Client(base_url=site,headers={'Cookie':SITE_COOKIE+'=synthetic-site-10','X-CSRF-Token':'synthetic-csrf'},timeout=15)
        self.addCleanup(self.site.close)

    def headers(self,uid=1):
        return {'Origin':self.server.origin,'X-Natsum-Intent':'1','Cookie':LOCAL_COOKIE+'='+self.tokens[uid]}

    def call(self,service,method,*args,uid=1,executor=None):
        value=self.client.post('/natsum-files/v1/natsum/gloom',headers=self.headers(uid),json={'service':service,'method':method,'args':list(args),**({'executor':executor} if executor else {})})
        self.assertEqual(value.status_code,200,value.text);return value.json()['value']

    def test_original_feedback_crud_parts_download_and_private_account_boundary(self):
        item=self.call('feedback','create',{'title':'Synthetic issue','description':'Owned boundary test','type':'feature','module':'其它','severity':'P2-中'})
        ident=item['id'];self.call('feedback','comment',ident,'Synthetic reply')
        self.assertEqual(len(self.call('feedback','get',ident)['comments']),1)
        data=b'Synthetic raw attachment\x00'*8192
        value=self.call('feedback','uploadAttachmentData',ident,'other',{'dataBase64':__import__('base64').b64encode(data).decode(),'filename':'synthetic.bin','contentType':'application/octet-stream'})
        self.assertEqual(value['sha256'],hashlib.sha256(data).hexdigest())
        url='/'+value['download_url']
        response=self.client.get(url,headers=self.headers());self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.content,data);self.assertIn('no-store',response.headers['cache-control'])
        self.assertIn('attachment',response.headers['content-disposition'])
        self.assertEqual(self.client.get(url).status_code,401)
        self.assertEqual(self.client.get(url,headers=self.headers(2)).status_code,404)
        self.assertEqual(self.call('feedback','list',{'limit':1})['total'],1)
        forged=self.client.post('/natsum-files/v1/natsum/feedback',headers=self.headers(),json={'path':'/api/harness/feedback/ticket','method':'GET','headers':{'cookie':'synthetic-site-2'}})
        self.assertEqual(forged.status_code,400)

    def test_original_publication_cache_lease_resources_and_release(self):
        snapshot=self.call('clientConfig','getSnapshot')
        self.assertIsInstance(snapshot,dict)
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w',zipfile.ZIP_DEFLATED) as archive:
            archive.writestr('index.html','<!doctype html><script src="./运行.js"></script>')
            archive.writestr('运行.js','parent.postMessage("synthetic-publication","*")')
        content=stream.getvalue()
        response=self.site.post('/api/admin/harness/client/assets?name=synthetic.zip',content=content)
        self.assertEqual(response.status_code,200,response.text);asset=response.json()
        bundle={'format':'zip','url':asset['src'],'sha256':asset['sha256'],'entry':'index.html','sizeBytes':len(content)}
        text=lambda content:{'format':'plaintext','content':content}
        notice={'code':0,'data':{'server_time':1,'language':'zh-CN','deliveries':[{'campaign_id':'synthetic-notice','priority':1,'resource_position':'popup','popup':{'title':text('合成内容'),'description':text('隔离测试'),'buttons':[],'hero':{'type':'bundle','bundle':{'bundle':{'src':asset['src'],'sha256':asset['sha256']},'entry':'index.html'}}}}]}}
        response=self.site.put('/api/admin/harness/client/publications/marketing',json={'value':notice})
        self.assertEqual(response.status_code,200,response.text)
        self.call('marketingTouch','query',{'locale':'zh-CN'})
        lease=self.call('cloudContent','prepare',{'bundle':bundle})
        url='/'+lease['url'];response=self.client.get(url)
        self.assertEqual(response.status_code,200,response.text)
        self.assertIn('sandbox allow-scripts',response.headers['content-security-policy'])
        script=url.rsplit('/',1)[0]+'/运行.js'
        self.assertEqual(self.client.get(script).text,'parent.postMessage("synthetic-publication","*")')
        self.assertEqual(self.client.get('/natsum-files/v1/natsum/content/not-a-valid-lease/index.html').status_code,404)
        self.call('cloudContent','release',{'leaseId':lease['leaseId']})
        self.assertEqual(self.client.get(url).status_code,404)

    def test_original_media_range_refresh_release_and_identity(self):
        import wave
        path=Path(self.server.workspace.root)/'synthetic.wav'
        with wave.open(str(path),'wb') as stream:
            stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(8000);stream.writeframes(b'\0\0'*800)
        lease=self.call('mediaPreview','prepare',{'path':str(path),'expectedKind':'audio'})
        self.assertEqual(lease['kind'],'host-range-url')
        url='/'+lease['url'];response=self.client.get(url,headers={**self.headers(),'Range':'bytes=0-3'})
        self.assertEqual(response.status_code,206,response.text);self.assertEqual(response.content,b'RIFF')
        self.assertEqual(response.headers['content-range'],'bytes 0-3/'+str(path.stat().st_size))
        self.assertEqual(self.client.get(url,headers=self.headers(2)).status_code,404)
        refreshed=self.call('mediaPreview','refreshPlaybackUrl',{'previewId':lease['previewId']})
        self.assertNotEqual(refreshed['url'],lease['url'])
        self.assertEqual(self.client.get(url,headers=self.headers()).status_code,404)
        url='/'+refreshed['url'];self.assertEqual(self.client.get(url,headers=self.headers()).content,path.read_bytes())
        self.call('mediaPreview','release',{'previewId':lease['previewId']})
        self.assertEqual(self.client.get(url,headers=self.headers()).status_code,404)

    def test_original_instructions_are_real_private_file_and_legacy_value_is_preserved(self):
        before=self.server.preferences.call({},self.server.history)
        self.server.preferences.call({'expectedRevision':before['revision'],'patch':{'userInstructions':'Synthetic legacy instructions'}},self.server.history)
        value=self.call('setting','getUserInstructions')
        path=Path(value['filePath']);self.assertTrue(path.is_relative_to(Path(self.server.data_root)))
        self.assertEqual(path.read_text(),'Synthetic legacy instructions')
        self.call('setting','saveUserInstructions','Synthetic canonical instructions')
        self.assertEqual(self.call('setting','getUserInstructions')['content'],'Synthetic canonical instructions')
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        self.call('setting','saveUserInstructions','')
        self.assertEqual(self.call('setting','getUserInstructions')['content'],'')
        self.call('setting','update',{'providerFamilyDomain':'gloom'},None,[])
        self.assertEqual(self.call('setting','get')['providerFamilyDomain'],'gloom')
        self.call('setting','update',{},None,['providerFamilyDomain'])
        self.assertNotIn('gloom.providerFamilyDomain',self.server.history.call({'op':'preferences'})['values'])

    def test_original_share_publishes_and_imports_actual_native_rows_without_inference(self):
        from omlx import OmlxBridge
        bridge=OmlxBridge(9,'','','')
        endpoint={'url':'http://127.0.0.1:9','scheme':'http','host':'127.0.0.1','port':9,'prefix':''}
        bridge.endpoint=lambda active=None:getattr(active,'service_endpoint',endpoint)
        bridge._headers=lambda active=None:{'Content-Type':'application/json'}
        bridge.models=lambda:[{'id':'fixture-model','provider':'oMLX','efforts':[],'loaded':True,'loading':False,'contextWindow':262144,'maxOutputTokens':2048,'service':'omlx'}]
        self.server.omlx=bridge;bridge.owner=self.server
        self.call('agent','createSession',{'workspacePath':self.server.workspace.root,'sessionId':'synthetic-original-import','model':{'providerId':'oMLX','modelId':'fixture-model'},'importedHistory':{'source':'claudeCode','messages':[{'role':'user','content':'Synthetic original question','timestamp':1000},{'role':'assistant','content':'Synthetic original response','timestamp':2000}]}},executor='zcode')
        scope={'workspacePath':self.server.workspace.root,'sessionId':'synthetic-original-import','selection':{'kind':'all'}}
        preflight=self.call('conversationShare','preflight',scope,executor='zcode')
        self.assertEqual(preflight['blockingIssues'],[])
        share=self.call('conversationShare','publish',{**scope,'title':'Synthetic published native rows','accessMode':'public_importable','clientRequestId':'synthetic-publish','disclosureAcceptedAt':100},'synthetic-publish-progress',executor='zcode')
        preview=self.call('conversationShare','getPreview',share['share_code'],executor='zcode')
        self.assertIn('Synthetic original response',json.dumps(preview))
        self.assertNotIn(self.server.workspace.root,json.dumps(preview))
        imported=self.call('conversationShare','importShare',{'shareCode':share['share_code'],'clientRequestId':'synthetic-import','targetWorkspacePath':self.server.workspace.root},'synthetic-import-progress',executor='zcode')
        copy=self.call('conversationShare','getImportedConversation',{'workspacePath':self.server.workspace.root,'contextId':imported['contextId']},executor='zcode')
        self.assertEqual(copy['rows'],preview['rows'])
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'],[])

    def test_share_raw_multipart_download_and_original_rejection_status(self):
        import subprocess
        data=json.loads(subprocess.check_output(['node','tests/fixtures/share-data.mjs'],cwd=ROOT,text=True))
        descriptor=data['artifacts'][0]
        response=self.client.post('/natsum-files/v1/natsum/conversationShare',headers=self.headers(),json={'path':'/api/harness/shares/preparations','method':'POST','body':{'client_request_id':'synthetic-raw-prepare','title':'Synthetic raw share','schema_version':1,'source_session_id':'synthetic-raw-source','artifact_count':1,'payload_sha256':data['payloadSha256'],'access_mode':'public_importable'}})
        self.assertEqual(response.status_code,200,response.text)
        wire=response.json()['value'];self.assertEqual(wire['status'],200,wire)
        preparation=wire['value']['data']['preparation_id']
        upload=self.client.post('/natsum-files/v1/natsum/shareUpload',headers={**self.headers(),'X-Natsum-Share-Preparation':preparation},data={'descriptor':json.dumps(descriptor)},files={'file':('synthetic.md',b'Owned synthetic artifact.\n','text/markdown')})
        self.assertEqual(upload.status_code,200,upload.text)
        self.assertEqual(upload.json()['code'],0)
        confirm=self.client.post('/natsum-files/v1/natsum/conversationShare',headers=self.headers(),json={'path':'/api/harness/shares/preparations/'+preparation+'/confirm','method':'POST','body':data['confirm']})
        self.assertEqual(confirm.status_code,200,confirm.text)
        self.assertEqual(confirm.json()['value']['status'],200,confirm.text)
        share=confirm.json()['value']['value']['data']
        code=share['share_code']
        preview=self.site.get('/api/harness/shares/'+code+'/preview').json()['data']
        artifact=preview['artifacts'][0]
        original=__import__('urllib.parse',fromlist=['urlsplit']).urlsplit(artifact['url'])
        url='/natsum-files/v1/natsum/shareDownload/'+code+'/'+artifact['artifact_id']+'?'+original.query
        download=self.client.get(url);self.assertEqual(download.status_code,200,download.text)
        self.assertEqual(download.content,b'Owned synthetic artifact.\n')
        missing=self.client.post('/natsum-files/v1/natsum/conversationShare',headers=self.headers(),json={'path':'/api/harness/shares/missing-synthetic-code/preview','method':'GET'})
        self.assertEqual(missing.status_code,200)
        self.assertEqual(missing.json()['value']['status'],404)
        self.assertIsInstance(missing.json()['value']['value']['code'],int)


if __name__=='__main__':unittest.main()
