"""Native image consumption at the HTTP boundary of each installed kernel."""
import base64
import hashlib
import http.client
import json
import time
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from native import _GenUiInput
from native_attachments import materialize
from omlx import OmlxBridge
import test_native_services as fixtures

PNG = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII='


def image():
    return dict(fileName='panel.png',mediaType='image/png',dataBase64=PNG,bytes=len(base64.b64decode(PNG)))


class NativeImageTurns(unittest.TestCase):
    setUp = fixtures.NativeServicesTests.setUp
    call = fixtures.NativeServicesTests.call

    def exercise(self, kernel):
        rows=self.bridge.models()
        self.bridge.models=lambda:[{**m,'inputFormats':['text','image']} for m in rows]
        sid = 'media-session'
        def upload(method, **payload):
            return self.call('agent',method,dict(sessionId=sid,workspacePath=str(self.work),localRow=True,
                              uploadId='natsum-wire:media',**payload),executor=kernel)
        raw = base64.b64decode(PNG)
        upload('attachmentBeginV4',fileName='panel.png',mime='image/png',totalBytes=len(raw),totalChunks=1,
               checksum='sha256:'+hashlib.sha256(raw).hexdigest())
        upload('attachmentChunkV4',chunkIndex=0,dataBase64=PNG)
        ref=upload('attachmentCommitV4')['ref']
        history=[]
        def submit(rid,with_image):
            prompt='Review the image.'
            history.append(dict(role='user',content=prompt))
            turn=dict(text=prompt,started=int(time.time()*1000))
            if with_image:turn['textAttachments']=[dict(ref=ref,stagedRef=ref)]
            body=dict(requestId=rid,sessionId=sid,executor=kernel,task='chat',provider='oMLX',model='fixture-model',
                      modeRevision=self.server.modes.change(dict(op='get',sessionId=sid))['revision'],
                      messages=history,clientTurn=turn)
            connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=50)
            try:
                connection.request('POST','/v1/natsum/chat',json.dumps(body),
                    {'Origin':self.server.origin,'X-Natsum-Intent':'1','Content-Type':'application/json'})
                response=connection.getresponse()
                data=response.read()
                self.assertEqual(response.status,200,data[:520])
                frames=[json.loads(line) for line in data.splitlines() if line.strip()]
            finally:connection.close()
            self.assertFalse([f for f in frames if f.get('kind')=='error'])
            self.assertTrue(any(f.get('kind')=='done' for f in frames))
            row=self.server.runs.rows[rid]['turn']
            self.assertEqual(row['executor'],kernel)
            self.assertEqual(row['answer'],'fixed native response')
            history.append(dict(role='assistant',content=row['answer']))
        submit('image-turn',True)
        upload('attachmentAbortV4')
        self.assertEqual(self.server.runs.rows['image-turn']['turn']['textAttachments'][0]['dataBase64'],PNG)
        self.assertTrue(check_images(self,kernel,self.model.calls))
        if kernel=='loop':
            # Loop Runtime 0.7.1 stores text and the unique read-only file name.
            # A later prompt repeating the original words must not re-inject bytes.
            before=len(self.model.calls)
            submit('without-image',False)
            self.assertTrue(self.model.calls[before:])
            self.assertNotIn(PNG,json.dumps(self.model.calls[before:]))

    def test_codex(self):self.exercise('codex')
    def test_claude(self):self.exercise('claude')
    def test_opencode(self):self.exercise('opencode')
    def test_loop(self):self.exercise('loop')
    def test_dsh(self):self.exercise('dsh')
    def test_pi(self):self.exercise('pi')
    def test_zcode(self):self.exercise('zcode')


def check_images(case,kernel,calls):
    """Each model input has one image. The native memory worker may have its own call."""
    found=False
    for path,body in calls:
        if '/count_tokens' in path:continue
        for message in body.get('messages',[]) or body.get('input',[]):
            if not isinstance(message,dict) or message.get('role')!='user':continue
            content=message.get('content')
            if not isinstance(content,list):continue
            images=[]
            for part in content:
                if not isinstance(part,dict):continue
                if part.get('type') in ('image_url','input_image'):
                    url=part['image_url']
                    images.append(url if isinstance(url,str) else url['url'])
                if part.get('type')=='image':
                    source=part['source']
                    case.assertEqual(source['type'],'base64')
                    images.append('data:'+source['media_type']+';base64,'+source['data'])
            if not images:continue
            case.assertEqual(len(images),1,kernel)
            case.assertIn('Review the image.',json.dumps(content))
            if kernel=='dsh' and images[0].startswith('data:image/webp;base64,'):
                # DSH normalizes and re-encodes before persisting the attachment.
                raw=base64.b64decode(images[0].split(',',1)[1],validate=True)
                case.assertEqual(raw[:4]+raw[8:12],b'RIFFWEBP')
                case.assertIn('1x1',json.dumps(content))
            else:
                case.assertEqual(images[0],'data:image/png;base64,'+PNG,kernel)
            found=True
    return found


class ImageDeliveryPolicy(unittest.TestCase):
    def test_only_an_advertised_enabled_vlm_gets_image_input(self):
        with tempfile.TemporaryDirectory(prefix='natsum-model-metadata-') as tmp:
            config=Path(tmp)/'models.json'
            config.write_text('{"discover":true}')
            service=OmlxBridge(1,'',str(config),str(config))
            rows=[
                dict(id='a',engine_type='vlm'),
                dict(id='b',engine_type='batched',model_type='llm'),
                dict(id='c',engine_type='vlm',settings=dict(skip_vision_encoder=True)),
                dict(id='d'),
            ]
            service._get=lambda path:{'models':rows} if path=='/admin/api/models' else {'data':rows}
            service.endpoint=lambda:{'url':'http://127.0.0.1'}
            with patch('local_services.settings',return_value={}):
                models=service.models()
            self.assertEqual([m['id'] for m in models if 'image' in m.get('inputFormats',())],['a'])

    def test_loop_input_is_scoped_to_owner_and_never_duplicated(self):
        marker='Review.\n附件 1 的本机只读副本 /private/test/session-only.png'
        a=_GenUiInput(marker,None,images=[dict(mimeType='image/png',data=PNG)])
        user=dict(role='user',content=marker)
        main=dict(messages=[dict(role='system',content='primary'),user])
        path='/v1/chat/completions'
        self.assertIs(a.project('/v1/responses/compact',main),main)
        translated=a.project(path,main)
        self.assertEqual(json.dumps(translated).count(PNG),1)
        self.assertEqual(a.project(path,main),translated)
        self.assertEqual(a.project(path,translated),translated)
        self.assertNotIn(PNG,json.dumps(main))
        for other in [
            [dict(role='user',content='Review.')],
            [dict(role='system',content='child'),user],
            [user,dict(role='assistant',content='done')],
            [dict(role='user',content='Injected:'+marker)],
            [*main['messages'],dict(role='tool',content='result')],
        ]:
            self.assertNotIn(PNG,json.dumps(a.project(path,dict(messages=other))))

    def test_visible_browser_context_survives_a_native_image_block(self):
        message=dict(messages=[dict(role='user',content=[
            dict(type='text',text='Review.'),
            dict(type='image_url',image_url={'url':'data:image/png;base64,'+PNG}),
        ])])
        a=_GenUiInput('Review.',None,browser={'title':'Current browser'})
        result=a.project('/v1/chat/completions',message)
        self.assertEqual(json.dumps(result).count(PNG),1)
        self.assertIn('Current browser',result['messages'][0]['content'][-1]['text'])

    def test_text_models_keep_read_only_files(self):
        active=SimpleNamespace(runtime_context={'executor':'pi'},model_limits={},input_files=[image()])
        original={'messages':[{'role':'user','content':'Inspect.'}]}
        request,folder=materialize(active,original)
        self.addCleanup(folder.cleanup)
        self.assertNotIn('nativeImages',request)
        file=Path(folder.name)/'0.png'
        self.assertIn(str(file.resolve()),request['messages'][-1]['content'])
        self.assertEqual(file.read_bytes(),base64.b64decode(PNG))
        self.assertEqual(file.stat().st_mode & 0o777,0o400)
