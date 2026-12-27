"""Original desktop guest, confirmation and persisted local turn on a private HTTP model."""
import json, os, secrets, shutil, subprocess, tempfile, threading, time, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from deeksuck_auth import AuthError
from service import Server, Workspace
from history import History
from model_services import LocalModelServices
import test_native_services as fixtures
import test_native_sandbox_input as inputs

ROOT = fixtures.ROOT


class SandboxRendererTests(unittest.TestCase):
    call = fixtures.NativeServicesTests.call

    def setUp(self):
        self.live = os.getenv('NATSUM_SANDBOX_LIVE') == '1'
        if not self.live:
            return fixtures.NativeServicesTests.setUp(self)
        config = Path.home() / 'Library/Application Support/Natsum/desktop.json'
        settings = json.loads(config.read_text())
        self.temp = tempfile.TemporaryDirectory(prefix='natsum-native-services-')
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name).resolve()
        self.work = root / 'workspace'
        self.work.mkdir()
        home = root / 'home'
        home.mkdir()
        data = root / 'private'
        self.enterContext(patch.dict(os.environ, HOME=str(home), XDG_CONFIG_HOME=str(home / '.config'),
            CODEX_HOME=str(home / '.codex'), CLAUDE_CONFIG_DIR=str(home / '.claude'),
            NATSUM_SERVICES_CONFIG=str(config), NATSUM_DATA_ROOT=str(data)))
        self.bridge = LocalModelServices(settings.get('omlxPort',8000), settings['omlxSettings'],
                                         settings['modelCatalog'], settings['modelPolicy'])
        self.assertIn(urlsplit(self.bridge.primary.endpoint()['url']).hostname, ('127.0.0.1', 'localhost', '::1'))
        workspace = Workspace(str(self.work))
        self.addCleanup(workspace.close)
        self.server = Server(0,workspace,'http://127.0.0.1:5188',omlx=self.bridge,title_provider=lambda _:None)
        self.server.origin = 'http://' + self.server.expected_host
        self.server.data_root = str(data)
        self.server.history = History(str(data / 'history.sqlite'), str(self.work), None)
        thread = threading.Thread(target=self.server.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(lambda: (self.server.shutdown(),self.server.server_close(),thread.join(),self.server.history.close()))

    def test_original_gen_ui_card(self):
        self.exercise(False)

    def test_original_mcp_app_panel(self):
        self.exercise(True)

    def exercise(self, plugin):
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
            self.bridge.models = lambda: [{**m, 'name': 'Local fixture', 'efforts': ['high'], 'defaultEffort': 'high'} for m in models]
        resident = [m for m in self.bridge.models() if m.get('loaded') and m.get('service')=='omlx' and m['provider']=='oMLX']
        self.assertEqual(len(resident),1,'One already-loaded local oMLX model is required')
        model = resident[0]
        marker = str(100000 + secrets.randbelow(900000)) if self.live else 'public-only'
        prompt = 'Review this chart.'
        if self.live:
            prompt = ('仅回复数字 ' + marker + '，不使用工具。' if plugin else
                      '只回复当前交互视图状态中 choice 字段的数字，不解释，不调用任何工具。')
        kernel = os.getenv('NATSUM_SANDBOX_KERNEL', 'pi')
        sid = 'sandbox-card'
        profile = Path(self.server.data_root) / 'features'
        composer = not plugin and os.getenv('NATSUM_SANDBOX_COMPOSER') == '1'
        check_tool = plugin and os.getenv('NATSUM_MCP_TOOL') == '1'
        if plugin:
            inputs.SandboxInputTests.enable_plugin(self)
            viewer = Path(self.server.data_root) / 'e2e-mcp-viewer/server.mjs'
            viewer.write_text(viewer.read_text().replace('<div id="opened">', """<button id="follow">Review</button>
              <script>document.getElementById('follow').onclick=async()=>{
                try {
                  await window.gloom.sendFollowUpMessage({prompt:'Review this chart.'});
                  document.body.dataset.result='submitted';
                } catch(error){document.body.dataset.result=String(error);}
              }</script><div id="opened">""").replace('Review this chart.',prompt))
            if check_tool:
                document = self.work / 'owned.e2edoc'
                document.write_text('Native permission proof')
                viewer.write_text(viewer.read_text().replace('<div id="opened">', """<button id="read">Open</button>
                  <script>document.getElementById('read').onclick=async()=>{
                    try {
                      const result=await window.gloom.callTool('open_document',{path:__PATH__});
                      document.body.dataset.opened=result.structuredContent?.opened||JSON.stringify(result);
                    } catch(error){document.body.dataset.opened=String(error);}
                  }</script><div id="opened">""".replace('__PATH__',json.dumps(str(document)))))
        page = profile / '.gloom/v2/visualizations/sandbox/card.html'
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text("""<button id="follow">Review</button>
        <script>
        document.getElementById('follow').onclick=async()=>{
          try {
            await window.gloom.setWidgetState({modelContent:{choice:'public-only'},privateContent:{secret:'private-only'}});
            await window.gloom.sendFollowUpMessage({prompt:'Review this chart.',title:'Chart'});
            document.body.dataset.result='submitted';
          } catch(error){ document.body.dataset.result=String(error); }
        }
        </script>""".replace('Review this chart.',prompt).replace('public-only',marker))
        selection = dict(providerId=model['provider'], modelId=model['id'], options={'reasoningLevel':model['defaultEffort']})
        if not os.getenv('NATSUM_SANDBOX_LEGACY'):
            self.call('session','createSession',dict(sessionId=sid, workspacePath=str(self.work), model=selection), executor=kernel)
        now = int(time.time() * 1000) - 15000
        turn = dict(id='initial', text='Inspect fixture', answer='Open the viewer' if plugin else f'::visualize{{path="{page}" title="Chart"}}',
                    reasoning='', model=model['id'], provider=model['provider'], effort=model['defaultEffort'], executor=kernel,
                    requestedExecutor=kernel, started=now, ended=now + 100, state='completedSuccess')
        self.server.history.call(dict(op='append', sessionId=sid, expectedTurnCount=0, turn=turn))
        runtime = ROOT / 'runtime/deps/electron/darwin-arm64/Electron.app/Contents/MacOS/Electron'
        with tempfile.TemporaryDirectory(prefix='natsum-electron-owner-') as directory:
            folder = Path(directory).resolve()
            env = dict(PATH=os.environ['PATH'], HOME=str(self.work), NATSUM_ELECTRON_OWNER_FIXTURE=str(folder),
                       NATSUM_MCP_PANEL='1' if plugin else '0',
                       NATSUM_SANDBOX_COMPOSER='1' if composer else '0',
                       NATSUM_MCP_TOOL=str(document) if check_tool else '',
                       NATSUM_SANDBOX_PROMPT=prompt, NATSUM_SANDBOX_MARKER=marker if self.live else '',
                       NATSUM_ELECTRON_OWNER_CONTEXT=json.dumps(dict(origin=self.server.origin, workspace=str(self.work),
                           profile=str(profile), ownerPid=os.getpid(), capability=self.server.internal_capability)))
            proc = subprocess.run([str(runtime), str(ROOT / 'tests/sandbox-native-ui.mjs')], env=env,
                                  capture_output=True, text=True, timeout=210 if self.live else 100)
            if report := os.getenv('NATSUM_PROJECT_REPORT'):
                report = Path(report) / ('plugin' if plugin else 'gen-ui')
                report.mkdir(exist_ok=True, parents=True)
                for item in ('sandbox.png', 'follow-up.png', 'ack.png', 'failure.json', 'permission.png'):
                    if (folder / item).exists():
                        shutil.copyfile(folder / item, Path(report) / item)
            if (folder / 'failure.json').exists():
                self.fail((folder / 'failure.json').read_text()[:2400] + '\n' + proc.stderr[-1700:])
            self.assertEqual(proc.returncode, 0, proc.stderr[-1450:])
            self.assertTrue((folder / 'done').exists())
        self.assertEqual(len(self.server.runs.rows), 1)
        row = next(iter(self.server.runs.rows.values()))
        end = time.monotonic() + 45
        while not row.get('done') and time.monotonic() < end:
            time.sleep(.05)
        self.assertEqual(row['turn']['state'], 'completedSuccess', row['turn'].get('error'))
        self.assertEqual(row['sessionId'], sid)
        self.assertEqual(row['turn']['executor'], kernel)
        self.assertEqual(row['turn']['text'], prompt)
        if self.live:
            self.assertIn(marker, row['turn']['answer'])
            self.assertNotIn('private-only', json.dumps(row['turn']))
            if not plugin:
                self.assertNotIn(marker, row['turn']['text'])
                self.assertFalse(row['turn'].get('tools'))
            print(json.dumps(dict(kernel=kernel, model=model['id'],source='composer' if composer else row['turn']['source']['kind'],
                                  generatedMarkerMatched=True, submissions=len(self.server.runs.rows))))
        if plugin:
            self.assertEqual(row['turn']['source'], {'kind':'pluginUi','pluginId':'e2e-mcp-viewer@inline','toolCallId':'surface:panel'})
            if check_tool:
                calls = (Path(self.server.data_root) / 'e2e-mcp-viewer-calls.jsonl').read_text().splitlines()
                self.assertEqual([json.loads(line)['path'] for line in calls],[str(document)])
            return
        if composer:
            self.assertNotIn('source',row['turn'])
            self.assertNotIn('genUiContext',row['turn'])
        else:
            self.assertEqual(row['turn']['source'], {'kind': 'genUi', 'title': 'Chart', 'path': str(page)})
        if self.live:
            return
        self.assertNotIn('private-only', json.dumps(self.model.calls))
        self.assertIn('public-only', json.dumps(self.model.calls))
        self.assertNotIn('public-only', json.dumps(row['turn']))
