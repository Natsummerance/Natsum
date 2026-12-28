"""Isolated V4 history, native files, real Chromium and Host range streaming."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time
import unittest
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend/natsum-service'))
import test_permissions_ui_016 as ui
from local_features import LocalFeatures
from omlx import ModelError
from test_native_image_turns import PNG
from test_native_turn_commands import change, edit


class AssistantDeliverables(unittest.TestCase):
    sid = 'owned-output-fixture'
    setUp = ui.KernelPermissionsUI016.setUp

    def test_native_stream_and_running_mark(self):
        # Let the real native renderer inspect the running state before the isolated
        # HTTP peer completes. No production endpoint or user session is contacted.
        (self.work / '现场验证.png').write_bytes(base64.b64decode(PNG))
        ready = threading.Event()
        self.addCleanup(ready.set)

        def deliver(_body):
            ready.wait(45)
            return 'Output complete. [现场验证](./现场验证.png)'

        self.model.response_for = deliver
        options = dict(origin=self.server.origin, sid=self.sid, live=True)
        with subprocess.Popen(['node', 'tests/assistant-deliverables.cjs', json.dumps(options)], cwd=ROOT,
                              env=dict(os.environ, TMPDIR=self.temp.name), stdout=subprocess.PIPE,
                              text=True) as browser:
            def progress():
                for line in browser.stdout:
                    if line.strip() == 'N confirmed':
                        ready.set()
            listener = threading.Thread(target=progress, daemon=True)
            listener.start()
            try:
                browser.wait(timeout=95)
            finally:
                if browser.poll() is None:
                    browser.kill()
                listener.join(3)
        self.assertEqual(browser.returncode, 0)
        self.assertTrue(ready.is_set() and self.model.calls)
        self.assertTrue(self.server.history.call(dict(op='load', sessionId=self.sid))['turns'][-1]['answer'].startswith('Output complete.'))

    def test_verify_each_path_and_recheck_on_media_read(self):
        current = self.work / '测试.png'
        current.write_bytes(base64.b64decode(PNG))
        outside = self.work.parent / 'not-owned.png'
        outside.write_bytes(current.read_bytes())
        missing = self.work / 'missing.png'
        worker = LocalFeatures(str(self.work), self.work.parent / 'service')
        self.addCleanup(worker.close)

        def call(method, **params):
            return worker.call({'service': 'file', 'method': method, 'args': [params]})

        def check(*paths):
            value = call('checkFilesExist', paths=[str(p) for p in paths])
            self.assertEqual([item['path'] for item in value], [str(p) for p in paths])
            return [item['exists'] for item in value]

        self.assertEqual(check(outside, current, missing, self.work), [False, True, False, False])
        broken = self.work / '损坏的片段.mp4'
        broken.write_bytes(b'\0\0\0\x01moov\xff')
        note = self.work / '笔记.md'
        note.write_bytes(current.read_bytes())

        def sizes():
            return call('checkFilesExist', paths=[str(p) for p in (current, outside, missing, broken, note)],
                        includeMediaDimensions=True)

        results = sizes()
        self.assertEqual([r['exists'] for r in results], [True, False, False, True, True])
        self.assertEqual([r.get('dimensions') for r in results], [dict(width=1, height=1), None, None, None, None])
        self.assertEqual(call('checkFilesExist', paths=[str(current)]), [{'path': str(current), 'exists': True}])
        self.assertEqual(call('readMediaPreview', path=str(current))['dataBase64'], PNG)
        with self.assertRaises(ModelError):
            call('readMediaPreview', path=str(outside))
        current.unlink()
        try:
            current.symlink_to(outside)
        except OSError:
            if os.name == 'nt':
                return
            raise
        self.assertEqual(check(current), [False])
        self.assertEqual(sizes()[0], {'path': str(current), 'exists': False})
        with self.assertRaises(ModelError):
            call('readMediaPreview', path=str(current))

    def exercise(self, mobile):
        # The only pictures and media in these tests are local, synthetic test frames.
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            self.skipTest('Browser test requires ffmpeg for a tiny, disposable video fixture')
        folder = self.work / '成果 目录'
        folder.mkdir()
        photo = folder / '海报 (终版).png'
        jpeg = folder / '尺寸测试.jpg'
        subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=1:d=1',
                        '-frames:v', '1', str(photo), '-frames:v', '1', str(jpeg)], check=True, timeout=15)
        portrait=folder/('竖图 '+('超长的文件名'*6)+'.png')
        subprocess.run([ffmpeg,'-v','error','-f','lavfi','-i','testsrc2=s=720x1280:r=1:d=1',
                        '-frames:v','1',str(portrait)],check=True,timeout=15)
        (folder / '示例.png').write_bytes(photo.read_bytes())
        (folder / '变更图.png').write_bytes(photo.read_bytes())
        (self.work / '图文.png').write_bytes(photo.read_bytes())
        video = folder / '短片 成果.mp4'
        # One fixture starts with the track metadata. The other keeps it after the media payload.
        fast_start = [] if mobile else ['-movflags', '+faststart']
        subprocess.run([ffmpeg, '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=s=320x180:r=10:d=2',
                        '-an', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', *fast_start, str(video)],
                       check=True, timeout=15)
        with wave.open(str(self.work / '测 试.wav'), 'wb') as stream:
            stream.setnchannels(1)
            stream.setsampwidth(2)
            stream.setframerate(8000)
            stream.writeframes(b'\0\0' * 8000)
        outside = self.work.parent / 'outside.png'
        outside.write_bytes(photo.read_bytes())
        try:
            (self.work / '越界.png').symlink_to(outside)
        except OSError:
            if os.name != 'nt':
                raise
        answer = '\n\n'.join([
            'Output ready.',
            f'[竖图](<./成果 目录/{portrait.name}>)',
            '[海报](<./成果 目录/海报 (终版).png>)',
            f'[同一文件]({photo.as_uri()})',
            '[打开视频](./成果%20目录/短片%20成果.mp4)',
            '`测 试.wav`',
            '![图文](./图文.png)',
            '[不存在](./失效.png)，[越界](./越界.png)',
            '[外部](https://example.invalid/not-a-local.mp4)',
            '[外部路径](<' + str(outside) + '>)',
            '```sh\nopen "./成果 目录/示例.png"\n```',
        ])
        now = int(time.time() * 1000) - 3000
        self.server.history.call(dict(op='append', sessionId=self.sid, expectedTurnCount=1, turn=dict(
            id='result', text='Make the files.', answer=answer, reasoning='', model='fixture-model',
            provider='oMLX', effort='high', executor='pi', requestedExecutor='auto',
            state='completedSuccess', started=now, ended=now + 10,
            **change(edit('成果 目录/变更图.png', None, 'generated')))))
        options = dict(origin=self.server.origin, sid=self.sid, mobile=mobile, portrait=portrait.name,
                       headerSamples=[str(p) for p in (photo, jpeg, video)])
        subprocess.run(['node', 'tests/assistant-deliverables.cjs', json.dumps(options)], cwd=ROOT,
                       env=dict(os.environ, TMPDIR=self.temp.name), check=True, timeout=125)
        self.assertFalse(self.model.calls)
        self.assertFalse(self.model.auxiliary_calls)

    def test_desktop(self):
        self.exercise(False)

    def test_pocket(self):
        self.exercise(True)


if __name__ == '__main__':
    unittest.main()
