"""Original voice contract over actual /gloom binary/event transport and mock ASR.

Uses generated PCM bytes, not a microphone, saved user audio or a loaded model.
"""
import base64
from email import policy
from email.parser import BytesParser
import http.server
import json
import inspect
import os
from pathlib import Path
import sys
import threading
import time
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'backend/natsum-service'),str(ROOT/'tests')]
import test_native_services as fixture
from local_features import LocalFeatures


class VoiceInputServices(unittest.TestCase):
    call=fixture.NativeServicesTests.call

    def setUp(self):
        fixture.NativeServicesTests.setUp(self)
        self.server.origin=f'http://127.0.0.1:{self.server.server_port}'
        class Asr(http.server.BaseHTTPRequestHandler):
            def log_message(self,*_):pass
            def do_GET(self):
                if self.path=='/local/voice-studio/models':value={'manual':True,'operation':None,'models':[{'id':'local-qwen-asr17','loaded':True}]}
                elif self.path=='/v1/models':value={'data':[{'id':'/synthetic/Qwen3-ASR-1.7B-8bit'}]}
                else:self.send_error(404);return
                body=json.dumps(value).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
            def do_POST(self):
                if self.path!='/v1/audio/transcriptions':self.send_error(404);return
                raw=self.rfile.read(int(self.headers['Content-Length']))
                message=BytesParser(policy=policy.default).parsebytes(('Content-Type: '+self.headers['Content-Type']+'\r\nMIME-Version: 1.0\r\n\r\n').encode()+raw)
                fields={part.get_param('name',header='content-disposition'):part.get_payload(decode=True) for part in message.iter_parts()}
                self.server.transcriptions.append((self.headers.get('X-VoiceStudio-Model'),fields))
                body='{"text":"合成"}\n{"text":"尾包"}'.encode();self.send_response(200);self.send_header('Content-Type','application/x-ndjson');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        asr=http.server.ThreadingHTTPServer(('127.0.0.1',0),Asr);asr.transcriptions=[]
        thread=threading.Thread(target=asr.serve_forever,daemon=True);thread.start()
        self.addCleanup(lambda:(asr.shutdown(),asr.server_close(),thread.join()))
        environment=patch.dict(os.environ,{'NATSUM_VOICE_STUDIO_ORIGIN':f'http://127.0.0.1:{asr.server_port}'})
        environment.start();self.addCleanup(environment.stop);self.asr=asr

    def test_original_contract_pcm_tail_completion_and_cancel_through_http(self):
        # Never let a missing forwarding hook accidentally target the real8001.
        self.assertIn('NATSUM_VOICE_STUDIO_ORIGIN',inspect.getsource(LocalFeatures.__init__))
        self.assertEqual(set(self.call('runtime','describe')['voiceInput']),{'start','sendAudio','finish','cancel','onEvent'})
        self.call('events','subscribe',{'id':'voice-contract','service':'voiceInput','event':'onEvent'})
        pcm=bytes(range(256))*4+b'\x11\x22'
        self.call('voiceInput','start',{'attemptId':'voice-http','language':'zh-CN'})
        self.call('voiceInput','sendAudio',{'attemptId':'voice-http','chunk':{'__natsumBytes':base64.b64encode(pcm).decode()}})
        self.call('voiceInput','finish',{'attemptId':'voice-http'})
        cursor=0;events=[];deadline=time.monotonic()+5
        while time.monotonic()<deadline:
            page=self.call('events','poll',{'id':'voice-contract','service':'voiceInput','after':cursor});cursor=page['cursor']
            events.extend(frame['value'] for frame in page['events'])
            if any(event['type'] in ('completed','error') for event in events):break
            time.sleep(.01)
        self.assertFalse([event for event in events if event['type']=='error'],events)
        self.assertEqual(next(event['text'] for event in events if event['type']=='completed'),'合成尾包')
        self.assertTrue(any(event['type']=='started' for event in events))
        self.assertEqual(len(self.asr.transcriptions),1)
        guard,fields=self.asr.transcriptions[0]
        self.assertEqual(guard,'local-qwen-asr17');self.assertEqual(fields['model'],b'/synthetic/Qwen3-ASR-1.7B-8bit')
        self.assertEqual(fields['file'][44:],pcm);self.assertEqual(fields['stream'],b'false')
        self.call('voiceInput','start',{'attemptId':'cancelled-http','language':'en-US'})
        self.call('voiceInput','cancel',{'attemptId':'cancelled-http'})
        self.call('voiceInput','sendAudio',{'attemptId':'cancelled-http','chunk':{'__natsumBytes':'AQI='}})
        self.call('voiceInput','finish',{'attemptId':'cancelled-http'})
        time.sleep(.05)
        self.assertEqual(len(self.asr.transcriptions),1)
        self.assertEqual(self.model.calls,[])
        self.call('events','unsubscribe',{'id':'voice-contract','service':'voiceInput'})


if __name__=='__main__':unittest.main()
