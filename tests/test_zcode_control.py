"""Official management without a selected model; owned HOME/plugin persistence."""
import json
import os
from pathlib import Path
import tempfile
import unittest

import test_native_services as fixture
from omlx import ModelError
from zcode_home import prepare_zcode_home, shared_plugin_link


class ZCodeControlTests(unittest.TestCase):
    setUp = fixture.NativeServicesTests.setUp
    call = fixture.NativeServicesTests.call

    def test_all_draft_kernels_share_one_workspace_plugin_catalog(self):
        scope = {"workspacePath": str(self.work)}
        baseline = None
        for executor in ("auto", "dsh", "codex", "loop", "pi", "claude", "opencode", "zcode"):
            with self.subTest(executor=executor):
                result = self.call("agent", "getPluginReferenceCatalog", scope, executor=executor)
                self.assertEqual(result["authority"], "workspace")
                identities = sorted(item.get("pluginId") or item.get("id") or item["name"]
                                    for item in result["plugins"])
                self.assertTrue(identities)
                if baseline is None:
                    baseline = identities
                self.assertEqual(identities, baseline)
        self.assertFalse(self.server.native_services.sessions)
        self.assertFalse(self.model.calls)

    def test_parallel_profiles_publish_one_canonical_plugin_catalog(self):
        from concurrent.futures import ThreadPoolExecutor
        scope = {'workspacePath':str(self.work)}
        self.assertTrue(self.call('agent','listPlugins',scope,executor='zcode')['plugins'])
        root = Path(self.server.data_root) / 'kernel-homes/zcode/plugins'
        partition = root / 'marketplaces/zcode-plugins-official/bundled-marketplace.json'

        def manifest_paths():
            entries = json.loads(partition.read_text())['manifest']['plugins']
            self.assertTrue(entries)
            return [Path(item['cachePath']) for item in entries]

        before = manifest_paths()
        self.assertTrue(all(path.is_relative_to(root / 'cache') for path in before), before[:1])
        identity = partition.stat()
        def open_session(sid):
            return self.call('session', 'createSession', {**scope, 'sessionId':sid,
                'model':{'providerId':'oMLX','modelId':'fixture-model'}}, executor='zcode')
        with ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(open_session, 'catalog-'+str(n)) for n in range(2)]
            futures.append(pool.submit(self.call, 'agent', 'listPlugins', scope, executor='zcode'))
            for future in futures:
                future.result(timeout=45)
        self.assertEqual(manifest_paths(), before)
        self.assertEqual(partition.stat().st_mtime_ns, identity.st_mtime_ns)
        profiles = {Path(actor.resources.profile) for actor in self.server.native_actors.actors.values()}
        self.assertEqual(len(profiles), 2)
        for profile in profiles:
            self.assertTrue((profile / 'sessions.db').is_file())
            self.assertIsNotNone(shared_plugin_link(self.server.data_root, profile / 'storage/cli/plugins'))
        self.assertEqual(self.model.calls, [])

    def test_no_model_management_options_survive_restart_and_native_session(self):
        catalog = self.bridge.models()
        self.bridge.models = lambda: []
        scope = {'workspacePath': str(self.work)}
        plugins = self.call('agent', 'listPlugins', scope, executor='zcode')['plugins']
        self.assertTrue(plugins)
        self.assertIsNone(self.server.native_actors)
        self.assertFalse(self.server.native_services.sessions)
        self.assertEqual(self.server.history.call({'op': 'list'})['sessions'], [])
        plugin_id = 'android-emulator@zcode-plugins-official'
        self.call('agent', 'configurePlugin', {**scope, 'pluginId': plugin_id,
                  'options': {'default_avd': 'natsum-synthetic-device'}, 'scope': 'user'}, executor='zcode')
        service = self.server.native_services
        query = {'method': 'plugins/readUserOptions', 'params': {'pluginId': plugin_id}}
        self.assertEqual(service.host_plugin_query(query)['values']['default_avd'], 'natsum-synthetic-device')
        control = self.server.zcode_control
        self.assertEqual(control.request('session/list', {'workspace': {'workspacePath': str(self.work),
                         'workspaceKey': str(self.work)}})['sessions'], [])
        with self.assertRaises(ModelError):
            control.request('session/create', {})
        control.close()
        self.assertEqual(service.host_plugin_query(query)['values']['default_avd'], 'natsum-synthetic-device')
        self.assertIsNot(self.server.zcode_control, control)
        self.bridge.models = lambda: catalog
        self.call('session', 'createSession', {**scope, 'sessionId': 'shared-user-config',
                  'model': {'providerId': 'oMLX', 'modelId': 'fixture-model'}}, executor='zcode')
        actor = next(iter(self.server.native_actors.actors.values()))
        self.assertEqual(actor.request('plugins/readUserOptions', query['params'])['values']['default_avd'],
                         'natsum-synthetic-device')
        profile = Path(actor.resources.profile)
        self.assertIsNotNone(shared_plugin_link(self.server.data_root, profile / 'storage/cli/plugins'))
        self.assertTrue((profile / 'sessions.db').is_file())
        self.assertFalse((Path(self.server.data_root) / 'kernel-homes/zcode/sessions.db').exists())
        self.assertEqual(self.model.calls, [])
        self.assertEqual(self.server.history.call({'op': 'list'})['sessions'], [])


class ZCodeHomeTests(unittest.TestCase):
    def test_owned_migration_preserves_sources_and_rejects_changed_link(self):
        with tempfile.TemporaryDirectory(prefix='natsum-zcode-owned-home-') as temp:
            root = Path(temp)
            profile = root / 'native-sessions' / ('a'*24) / 'synthetic' / 'zcode/native-state' / ('b'*64)
            legacy = profile / '.zcode/cli/config.json'
            legacy.parent.mkdir(parents=True)
            value = {'features': {'mcp': True}, 'plugins': {'synthetic': {'enabled': True}},
                     'mcp': {'servers': {'natsum_web': {'url': 'http://127.0.0.1:12345/mcp'},
                                         'owned-custom': {'url': 'https://example.invalid/mcp'}}}}
            legacy.write_text(json.dumps(value))
            old_plugins = profile / 'storage/cli/plugins'
            old_plugins.mkdir(parents=True)
            (old_plugins / 'synthetic-cache.txt').write_text('owned-cache')
            home = Path(prepare_zcode_home(root, profile))
            configured = json.loads((home / '.zcode/cli/config.json').read_text())
            self.assertEqual(json.loads(legacy.read_text()), value)
            self.assertNotIn('natsum_web', configured['mcp']['servers'])
            self.assertIn('owned-custom', configured['mcp']['servers'])
            self.assertEqual((home / 'plugins/synthetic-cache.txt').read_text(), 'owned-cache')
            self.assertTrue(list(old_plugins.parent.glob('plugins-before-share-*')))
            before = shared_plugin_link(root, old_plugins)
            self.assertIsNotNone(before)
            configured['plugins']['synthetic']['enabled'] = False
            (home / '.zcode/cli/config.json').write_text(json.dumps(configured))
            prepare_zcode_home(root, profile)
            self.assertFalse(json.loads((home / '.zcode/cli/config.json').read_text())['plugins']['synthetic']['enabled'])
            if os.name == "nt":
                import _winapi
                old_plugins.rmdir()
                other = root / "wrong-plugins"
                other.mkdir()
                _winapi.CreateJunction(str(other), str(old_plugins))
            else:
                old_plugins.unlink()
                old_plugins.symlink_to(root)
            self.assertIsNone(shared_plugin_link(root, old_plugins))
            with self.assertRaises(ModelError):
                prepare_zcode_home(root, profile)


if __name__ == '__main__':
    unittest.main()
