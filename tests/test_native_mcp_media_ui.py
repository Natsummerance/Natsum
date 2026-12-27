"""Real, isolated Electron guest using the upstream Apps SDK for image blocks and sampling."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import time
import unittest
from types import SimpleNamespace

from deeksuck_auth import AuthError
from service import Workspace
import test_native_sandbox_input as inputs
import test_sandbox_native_ui as desktop
from test_native_image_turns import PNG, check_images

ROOT = desktop.ROOT
APP = """
import { App, PostMessageTransport } from '@modelcontextprotocol/ext-apps';
const app = new App({name:'media-test',version:'1'}, {}, {autoResize:false});
const state = document.body.dataset;
const palette=__PALETTE__;
const preview=document.createElement('canvas');
if (palette.length) {
  preview.width=preview.height=256;
  const ctx=preview.getContext('2d');
  palette.forEach((color,i)=>{
    ctx.fillStyle=color;
    ctx.fillRect((i%2)*128,Math.floor(i/2)*128,128,128);
  });
  preview.style.display='block';
  document.body.append(preview);
}
const image=palette.length ? preview.toDataURL().split(',')[1] : '__PNG__';
const invoke = (id, operation) => document.getElementById(id).onclick = async () => {
  state.result='';
  try {
    const response = await operation();
    state.result = response?.isError ? JSON.stringify(response) : 'ok';
  } catch (error) { state.result=String(error); }
};
const post = (mimeType) => app.sendMessage({role:'user', content:[
  {type:'text', text:__PROMPT__},
  {type:'image', mimeType, data:image},
]});
invoke('invalid', () => post('image/gif'));
invoke('follow', () => post('image/png'));
invoke('context', () => app.updateModelContext({content:[
  {type:'text',text:'Context test marker'},
  {type:'image',mimeType:'image/png',data:image},
]}));
invoke('sample', async () => {
  if (!app.getHostCapabilities()?.sampling) throw Error('missing sampling capability');
  const response=await app.createSamplingMessage({
    messages:[{role:'user',content:{type:'text',text:'SAMPLE-TEST-MARKER. Reply with only 61824.'}}],
    includeContext:'none',maxTokens:1024,
  });
  state.sample = JSON.stringify(response);
});
app.connect(new PostMessageTransport(window.parent, window.parent))
  .then(() => state.ready='1').catch(error => state.result=String(error));
"""


class McpMediaUI(unittest.TestCase):
    setUp = desktop.SandboxRendererTests.setUp
    call = desktop.SandboxRendererTests.call

    def enable_panel(self, prompt, palette):
        inputs.SandboxInputTests.enable_plugin(self)
        viewer = Path(self.server.data_root) / 'e2e-mcp-viewer/server.mjs'
        source = viewer.read_text()
        start = source.index('const PAGE = ')
        end = source.index(';', source.index('</html>', start))
        root = ROOT / 'frontend/gloom-app'
        script = APP.replace('__PNG__',PNG).replace('__PROMPT__',json.dumps(prompt)).replace('__PALETTE__',json.dumps(palette))
        sdk = subprocess.run([str(root / 'node_modules/.bin/esbuild'), '--bundle', '--minify', '--platform=browser'],
            cwd=root, input=script, text=True, check=True, capture_output=True).stdout
        html = ('<!doctype html><body><button id="invalid">Invalid image</button>'
                '<button id="follow">Send image</button><button id="sample">Sample</button>'
                '<button id="context">Include in next turn</button>'
                '<script>' + sdk + '</script></body>')
        viewer.write_text(source[:start] + 'const PAGE = ' + json.dumps(html) + source[end:])

    def test_mcp_sdk(self):
        renderer = Path(os.getenv('NATSUM_SANDBOX_RENDERER', ROOT / 'backend/natsum-electron/dist/renderer'))
        web = Path(os.getenv('NATSUM_PROJECT_DIST', ROOT / 'frontend/gloom-app/natsum-web-dist'))
        frontend = Path(self.temp.name) / 'frontend'
        shutil.copytree(renderer, frontend / 'assets/electron')
        shutil.copytree(web / 'assets/dumps', frontend / 'assets/dumps')
        shutil.copyfile(web / 'favicon.ico', frontend / 'favicon.ico')
        self.server.frontend = Workspace(str(frontend))
        self.addCleanup(self.server.frontend.close)

        def content(_token, params):
            if params == {'op': 'info'}:
                return {'origin': self.server.origin, 'appVersion': '0.1.9'}
            raise AuthError(503, 'fixture_site_disabled', 'No external website')

        self.server.deeksuck = SimpleNamespace(_get=lambda _: None, origin=lambda: self.server.origin,
            session=lambda *_: ({'authenticated': False}, None), client_content=content)
        models = self.bridge.models()
        if not self.live:
            self.bridge.models = lambda: [{**m, 'name':'Local fixture', 'efforts':['high'], 'defaultEffort':'high',
                                           'inputFormats':['text','image']} for m in models]
        resident = [m for m in self.bridge.models() if m.get('loaded') and m.get('service')=='omlx' and m['provider']=='oMLX']
        self.assertEqual(len(resident),1,'One already-loaded local oMLX model is required')
        model = resident[0]
        kernel = os.getenv('NATSUM_SANDBOX_KERNEL', 'pi')
        sample = os.getenv('NATSUM_MCP_SAMPLE') == '1'
        context = not sample and not self.live and os.getenv('NATSUM_MCP_CONTEXT') == '1'
        grid = not sample and (self.live or os.getenv('NATSUM_MCP_GRID') == '1')
        palette = []
        prompt = 'Review the image.'
        if grid:
            self.assertIn('image', model.get('inputFormats') or [],'Current model does not advertise vision')
            colors = {'#ff0000':'红','#00cc00':'绿','#0000ff':'蓝','#ffff00':'黄'}
            palette = list(colors)
            secrets.SystemRandom().shuffle(palette)
            prompt = '看图片的四个色块，左上角是什么颜色？只回复一个中文颜色名，不要解释，不调用任何工具。'
        self.enable_panel(prompt,palette)
        sid = 'sandbox-card'
        selection = dict(providerId=model['provider'], modelId=model['id'], options={'reasoningLevel':model['defaultEffort']})
        self.call('session','createSession',dict(sessionId=sid, workspacePath=str(self.work), model=selection), executor=kernel)
        now = int(time.time()*1000)-15000
        turn = dict(id='initial', text='Inspect fixture', answer='Open the viewer',
                    reasoning='', model=model['id'], provider=model['provider'], effort=model['defaultEffort'], executor=kernel,
                    requestedExecutor=kernel, started=now, ended=now + 100, state='completedSuccess')
        self.server.history.call(dict(op='append', sessionId=sid, expectedTurnCount=0, turn=turn))
        runtime = ROOT / 'runtime/deps/electron/darwin-arm64/Electron.app/Contents/MacOS/Electron'
        with tempfile.TemporaryDirectory(prefix='natsum-electron-owner-') as directory:
            folder = Path(directory).resolve()
            env = dict(PATH=os.environ['PATH'], HOME=str(self.work), NATSUM_ELECTRON_OWNER_FIXTURE=str(folder),
                       NATSUM_MCP_SAMPLE='1' if sample else '0', NATSUM_MCP_MODEL=model['id'],
                       NATSUM_MCP_CONTEXT='1' if context else '0',
                       NATSUM_MCP_PROMPT=prompt, NATSUM_MCP_WIDTH='256' if grid else '1',
                       NATSUM_SANDBOX_LIVE='1' if self.live else '0',
                       NATSUM_ELECTRON_OWNER_CONTEXT=json.dumps(dict(origin=self.server.origin, workspace=str(self.work),
                           profile=str(Path(self.server.data_root)/'features'), ownerPid=os.getpid(), capability=self.server.internal_capability)))
            proc = subprocess.run([str(runtime), str(ROOT / 'tests/isolated-mcp-ui.mjs')], env=env,
                                  capture_output=True, text=True, timeout=200 if self.live else 95)
            if report := os.getenv('NATSUM_PROJECT_REPORT'):
                report = Path(report) / ('sample' if sample else 'media')
                report.mkdir(exist_ok=True, parents=True)
                for item in ('sandbox.png','follow-up.png','ack.png','failure.json'):
                    if (folder/item).exists():
                        shutil.copyfile(folder/item, report/item)
            if (folder/'failure.json').exists():
                self.fail((folder/'failure.json').read_text()[:2700] + '\n' + proc.stderr[-900:])
            self.assertEqual(proc.returncode,0,proc.stderr[-1450:])
            self.assertTrue((folder/'done').exists())
            if grid:expected_hash=(folder/'image.sha256').read_text()
        if sample:
            self.assertFalse(self.server.runs and self.server.runs.rows)
            if not self.live:
                self.assertEqual(sum('SAMPLE-TEST-MARKER' in json.dumps(call) for call in self.model.calls),1)
            return
        self.assertEqual(len(self.server.runs.rows),1)
        row = next(iter(self.server.runs.rows.values()))
        end = time.monotonic()+45
        while not row.get('done') and time.monotonic()<end:
            time.sleep(.05)
        turn = row['turn']
        self.assertEqual(turn['state'],'completedSuccess',turn.get('error'))
        self.assertEqual(row['sessionId'], sid)
        self.assertEqual(turn['executor'], kernel)
        if context:
            self.assertNotIn('source',turn)
            self.assertTrue(turn['text'].startswith(prompt))
            self.assertEqual(turn['text'].count('Context test marker'),1)
            self.assertNotIn(PNG,turn['text'])
        else:
            self.assertEqual(turn['source'],dict(kind='pluginUi',pluginId='e2e-mcp-viewer@inline',toolCallId='surface:panel'))
            self.assertEqual(turn['text'],prompt)
        self.assertEqual(len(turn['textAttachments']),1)
        image = turn['textAttachments'][0]
        self.assertEqual(image['mime'],'image/png')
        raw=base64.b64decode(image['dataBase64'],validate=True)
        self.assertEqual(image['bytes'],len(raw))
        if grid:
            self.assertEqual(hashlib.sha256(raw).hexdigest(),expected_hash)
            if self.live:
                self.assertFalse(turn.get('tools'))
                self.assertEqual(turn['answer'].strip().rstrip('。.!！').removesuffix('色'),colors[palette[0]])
            elif kernel!='dsh':
                self.assertIn(image['dataBase64'],json.dumps(self.model.calls))
            print(json.dumps({'kernel':kernel,'imageBytes':len(raw),'colorMatched':True if self.live else None}))
        else:
            self.assertEqual(image['dataBase64'],PNG)
            payload = json.dumps(self.model.calls)
            self.assertIn('Review the image.',payload)
            self.assertTrue(check_images(self,kernel,self.model.calls))
            print(json.dumps({'kernel':kernel,'imageBytes':image['bytes'],'modelImage':True}))
