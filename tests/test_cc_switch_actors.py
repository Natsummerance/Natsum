"""cc-switch 活体验证：真实 HTTP 服务 + 原生内核进程 + 合成模型对端。

切换供应商后启动 claude/codex actor 各一次，确认模型请求经 NATSUM 中转
（InferenceHandler → 合成上游）到达，回复持久化，且 runner 启动时物化的
profile 配置（settings.json / config.toml）指向中转。"""
import http.client
import http.server
import json
import os
import subprocess
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import test_native_harness as fixtures

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend/natsum-service'))
from history import History
from omlx import OmlxBridge
from service import Server, Workspace
import cc_switch


class ServiceCcSwitchActors(unittest.TestCase):
    def test_switch_during_launch_refuses_the_stale_snapshot(self):
        with tempfile.TemporaryDirectory(prefix='natsum-route-test-') as root:
            _,digest=cc_switch.route_snapshot(root,'claude')
            env={'PATH':os.environ['PATH'],'HOME':root,'NATSUM_CC_SWITCH_FILE':str(cc_switch.state_file(root)),
                 'NATSUM_CC_SWITCH_DIGEST':digest}
            script="""
            import {ccSwitchTarget} from './backend/native-cc-switch.mjs';
            try{console.log(ccSwitchTarget('claude').mode)}catch{process.exitCode=7}
            """
            def resolve():
                return subprocess.run(['node','--input-type=module','-e',script],cwd=ROOT,env=env,
                                      capture_output=True,text=True,timeout=5)
            self.assertEqual(resolve().stdout.strip(),'relay')
            cc_switch.switch_state(root,'codex','official')
            self.assertEqual(resolve().stdout.strip(),'relay')
            cc_switch.switch_state(root,'claude','official')
            self.assertEqual(resolve().returncode,7)
            env['NATSUM_CC_SWITCH_DIGEST']=cc_switch.route_snapshot(root,'claude')[1]
            self.assertEqual(resolve().stdout.strip(),'official')

    @patch.dict(os.environ, ANTHROPIC_API_KEY="", ANTHROPIC_AUTH_TOKEN="", OPENAI_API_KEY="")
    def exercise(self, kernel, profile_file, materialize_assert):
        with tempfile.TemporaryDirectory(prefix='natsum-cc-switch-actors-') as temporary:
            root = Path(temporary).resolve(); work = root / 'workspace'; work.mkdir()
            class RecordingPeer(fixtures.MockModel):
                def do_POST(self):
                    if self.path.startswith('/custom/'):
                        self.server.custom_auth.append((self.headers.get('Authorization'), self.headers.get('x-api-key')))
                    super().do_POST()
            model = http.server.ThreadingHTTPServer(('127.0.0.1', 0), RecordingPeer)
            model.custom_auth = []
            model.calls = []; model.tool_kernel = kernel; model.background = True
            model_thread = threading.Thread(target=model.serve_forever, daemon=True); model_thread.start()
            target = {'url': f'http://127.0.0.1:{model.server_port}', 'scheme': 'http',
                      'host': '127.0.0.1', 'port': model.server_port, 'prefix': ''}
            bridge = OmlxBridge(model.server_port, '', '', '')
            bridge.endpoint = lambda active=None: getattr(active, 'service_endpoint', target)
            bridge._headers = lambda active=None: {'Content-Type': 'application/json'}
            bridge.models = lambda: [{'id': 'fixture-model', 'provider': 'oMLX', 'efforts': [], 'loaded': True,
                                      'loading': False, 'contextWindow': 262144, 'maxOutputTokens': 2048,
                                      'service': 'omlx'}]
            workspace = Workspace(str(work)); server = Server(0, workspace, 'http://127.0.0.1:5188',
                                                              omlx=bridge, title_provider=lambda _: None)
            server.data_root = str(root / 'private'); server.history = History(str(root / 'private/history.sqlite'), str(work), None)
            thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()

            def post(path, body):
                connection = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=120)
                connection.request('POST', '/v1/natsum/' + path, json.dumps(body),
                                   {'Content-Type': 'application/json', 'Origin': server.origin, 'X-Natsum-Intent': '1'})
                response = connection.getresponse(); raw = response.read(); kind = response.getheader('Content-Type', ''); status = response.status
                connection.close()
                self.assertEqual(status, 200, raw[:500])
                return [json.loads(line) for line in raw.splitlines()] if kind.startswith('application/x-ndjson') else json.loads(raw)['value']

            try:
                # 1. list 暴露两个内置内核与默认选择。
                listing = post('cc-switch', {'op': 'list'})
                self.assertEqual([item['id'] for item in listing['kernels']], ['claude', 'codex'])
                self.assertEqual(listing['relayBaseUrl'], target['url'])
                for item in listing['kernels']:
                    self.assertEqual(item['selected'], 'deeksuck-omlx')
                    self.assertEqual([row['id'] for row in item['providers']][:2], ['deeksuck-omlx', 'official'])
                self.assertFalse(cc_switch.state_file(server.data_root).exists())

                # 2. 显式切换到 deeksuck-omlx 并持久化。
                view = post('cc-switch', {'op': 'switch', 'kernel': kernel, 'provider': 'deeksuck-omlx'})
                self.assertEqual(view['relayBaseUrl'], target['url'])
                selected = [item for item in view['kernels'] if item['id'] == kernel][0]['selected']
                self.assertEqual(selected, 'deeksuck-omlx')
                self.assertEqual(cc_switch.resolve_target(server.data_root, kernel)['mode'], 'relay')

                # 3. 启动 actor 跑一轮：模型请求必须经中转到达合成上游。
                mode = post('modes', {'op': 'permission', 'sessionId': 'fixture-session', 'value': 'danger-full-access'})
                calls_before = len(model.calls)
                frames = post('chat', {'requestId': 'cc-switch-turn', 'sessionId': 'fixture-session',
                                       'modeRevision': mode['revision'], 'executor': kernel, 'provider': 'oMLX',
                                       'model': 'fixture-model',
                                       'messages': [{'role': 'user', 'content': 'Create the synthetic native proof and return.'}]})
                self.assertTrue(any(frame['kind'] == 'done' for frame in frames), frames[-5:])
                suffix = '/v1/messages' if kernel == 'claude' else '/v1/responses'
                relay_paths = [path for path, _ in model.calls[calls_before:] if path.split('?')[0].endswith(suffix)]
                self.assertTrue(relay_paths, model.calls[calls_before:])

                # 4. 回复持久化（readSessionMessages 等价的历史读取）。
                saved = post('history', {'op': 'load', 'sessionId': 'fixture-session'})['turns']
                self.assertEqual(len(saved), 1)
                self.assertEqual(saved[0]['state'], 'completedSuccess')
                self.assertIn('fixed native response', saved[0]['answer'])

                # 5. runner 启动时物化的 profile 配置指向中转。
                profiles = list((Path(server.data_root) / 'native-sessions').glob(f'*/*/{kernel}/native-state/*'))
                self.assertEqual(len(profiles), 1, profiles)
                materialize_assert(profiles[0])

                # 6. 首轮的后台作业会在 done 后回传 task-notification，必须等到原
                # actor 真正空闲再切换同一会话。旧模型不能收到新提示，反之亦然。
                actor = next(iter(server.native_actors.actors.values()))
                deadline = time.monotonic() + 18
                while time.monotonic() < deadline:
                    with actor.lock:
                        idle = actor.ready.is_set() and not (actor.actor_background or {}).get('active') and not actor.resources.server.model_active
                    if ((work / 'native-proof.txt').is_file() and idle and
                        (kernel != 'claude' or any('task-notification' in str(body.get('messages', [])) for _, body in model.calls))):
                        break
                    time.sleep(.08)
                else:
                    self.fail('the initial native background job did not finish')
                self.assertEqual((work / 'native-proof.txt').read_text(), 'native-tool-ok')
                original = json.loads((profiles[0] / 'session.json').read_text())
                provider = {'id': 'other-local', 'name': 'Loopback only', 'baseUrl': target['url'] + '/custom'}
                if kernel == 'claude':
                    provider['apiKey'] = 'synthetic-other-key'
                post('cc-switch', {'op': 'addCustom', 'kernel': kernel, 'provider': provider})
                post('cc-switch', {'op': 'switch', 'kernel': kernel, 'provider': provider['id']})
                calls_before = len(model.calls)
                frames = post('chat', {'requestId': 'cc-switch-custom', 'sessionId': 'fixture-session',
                                       'modeRevision': mode['revision'], 'executor': kernel, 'provider': 'oMLX',
                                       'model': 'fixture-model',
                                       'messages': [{'role': 'user', 'content': 'CUSTOM_ONLY_132, return the fixed response.'}]})
                self.assertTrue(any(frame['kind'] == 'done' for frame in frames), frames[-5:])
                custom = [(path.split('?')[0], body) for path, body in model.calls[calls_before:] if 'CUSTOM_ONLY_132' in str(body)]
                self.assertEqual([path for path, _ in custom], ['/custom' + suffix])
                self.assertIn('Create the synthetic native proof', str(custom[0][1]))
                self.assertTrue(model.custom_auth)
                if kernel == 'claude':
                    self.assertTrue(all(
                        auth in (None, 'Bearer synthetic-other-key') and key in (None, 'synthetic-other-key')
                        and (auth or key) for auth, key in model.custom_auth))
                else:
                    self.assertTrue(all(pair == (None, None) for pair in model.custom_auth))
                restored = json.loads((profiles[0] / 'session.json').read_text())
                self.assertTrue(original.get('sessionId'))
                self.assertEqual(restored['sessionId'], original['sessionId'])

                # 7. 切到内置官方：状态持久化，且新会话的 actor 不再经过中转。
                view = post('cc-switch', {'op': 'switch', 'kernel': kernel, 'provider': 'official'})
                self.assertEqual([item for item in view['kernels'] if item['id'] == kernel][0]['selected'], 'official')
                self.assertEqual(cc_switch.resolve_target(server.data_root, kernel)['mode'], 'official')
                calls_before = len(model.calls)
                official_mode = post('modes', {'op': 'permission', 'sessionId': 'official-session',
                                               'value': 'danger-full-access'})
                frames = post('chat', {'requestId': 'cc-switch-official', 'sessionId': 'official-session',
                                       'modeRevision': official_mode['revision'], 'executor': kernel, 'provider': 'oMLX',
                                       'model': 'fixture-model',
                                       'messages': [{'role': 'user', 'content': 'Return the fixed native response.'}]})
                self.assertTrue(any(frame['kind'] in ('done', 'error') for frame in frames), frames[-5:])
                official_paths = [path for path, _ in model.calls[calls_before:]
                                  if path.split('?')[0].endswith(suffix)]
                self.assertEqual(official_paths, [], 'official target must not use the Natsum relay')
            finally:
                server.shutdown(); server.server_close(); thread.join(); server.history.close(); workspace.close()
                model.shutdown(); model.server_close(); model_thread.join()

    def test_codex_relay_switch_live(self):
        def check(profile):
            text = (profile / 'config.toml').read_text()
            self.assertIn('model_provider = "natsum"', text)
            self.assertRegex(text, r'base_url = "http://127\.0\.0\.1:\d+/v1"')
            self.assertIn('env_key = "NATSUM_OPENAI_API_KEY"', text)
            self.assertIn('wire_api = "responses"', text)
        self.exercise('codex', 'config.toml', check)

    def test_claude_relay_switch_live(self):
        def check(profile):
            env = json.loads((profile / 'settings.json').read_text())['env']
            self.assertRegex(env['ANTHROPIC_BASE_URL'], r'^http://127\.0\.0\.1:\d+$')
            self.assertTrue(env.get('ANTHROPIC_AUTH_TOKEN'))
            self.assertEqual(env['ANTHROPIC_AUTH_TOKEN'], env['ANTHROPIC_API_KEY'])
        self.exercise('claude', 'settings.json', check)


if __name__ == '__main__':
    unittest.main()
