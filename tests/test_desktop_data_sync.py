"""Exercise original sync contracts on two temporary Natsum owners, no model requests."""
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'backend/natsum-service'))
import test_worktree_integration as host_tests


class DesktopDataSync(unittest.TestCase):
    def setUp(self):
        home = self.enterContext(tempfile.TemporaryDirectory(prefix='natsum-sync-home-'))
        self.enterContext(patch.dict(os.environ, HOME=home, XDG_CONFIG_HOME=home + '/.config'))

    def owner(self):
        fixture = host_tests.WorktreeHostIntegrationTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        fixture.call('runtime', 'describe')
        return fixture

    def test_desktop_source_sync(self):
        sender, target = self.owner(), self.owner()
        profile = Path(sender.server.data_root) / 'features'
        local = profile / '.gloom'
        plugin = local / 'plugins' / 'demo'
        disabled = dict(type='process', command='/usr/bin/true', args=[], enabled=False)
        config = dict(plugins={'dirs': [str(plugin)]},
                      mcp={'servers': {'natsum-disabled': dict(command='/usr/bin/true', args=[], enabled=False)}},
                      hooks={'enabled': False, 'events': {'PreToolUse': [{'hooks': [disabled]}]}})
        files = {
            local / 'agents/sample-reader.md': '---\nname: sample-reader\ndescription: A sample agent\n---\nRead the file.\n',
            local / 'skills/demo-tool/SKILL.md': '---\nname: demo-tool\ndescription: A test skill\n---\nUse a sample file.\n',
            local / 'commands/sample.md': '---\ndescription: Sample command\n---\nRead the sample file.\n',
            plugin / '.gloom-plugin/plugin.json': json.dumps(dict(name='sync-demo', version='1.0.0')),
            plugin / 'commands/sync-demo.md': 'Run the local sample.\n',
            local / 'cli/config.json': json.dumps(config),
        }
        (profile / '.claude/commands').mkdir(parents=True)
        (profile / '.claude/CLAUDE.md').write_text('Only for the private fixture.\n')
        (profile / '.claude/commands/native-import.md').write_text('Read the fixture.\n')
        sender.call('deviceSyncState', 'recordDeviceSyncResult', dict(sourceServerId='before-sync',result='partial'))
        for file, content in files.items():
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(content)
        # All-local, inert markdown plugin. Never consult a personal market or spawn an executable.
        market = Path(sender.server.workspace.root) / 'desk-market'
        fixture = market / 'plugins/sample-echo'
        for path, text in {
            market / '.claude-plugin/marketplace.json': json.dumps(dict(name='desk-market', owner={'name': 'Test'},
                plugins=[dict(name=fixture.name, version='1.0.0', source='./plugins/sample-echo')])),
            fixture / '.claude-plugin/plugin.json': json.dumps(dict(name=fixture.name, version='1.0.0')),
            fixture / 'commands/say.md': 'Reply with the supplied text.\n',
        }.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        token = secrets.token_urlsafe(36)
        server = target.server.local_features
        address = server.source_server_call('serve', dict(serverId='sync-target', authToken=token, port=0))
        self.addCleanup(server.source_server_call, 'close')
        params = dict(origin=sender.server.origin, workspace=sender.server.workspace.root, profile=str(profile),
                      ownerPid=os.getpid(), capability=sender.server.internal_capability)
        data = dict(port=address['port'], token=token, sender=params, targetWorkspace=target.server.workspace.root,
                    targetProfile=str(Path(target.server.data_root) / 'features'))
        proc = subprocess.run(['node', '--import', 'tsx', str(ROOT / 'tests/desktop-data-sync.mjs')],
                              cwd=ROOT / 'frontend/gloom-app', input=json.dumps(data),
                              env={**os.environ, 'TSX_TSCONFIG_PATH': 'packages/ui/tsconfig.json'},
                              text=True, capture_output=True, timeout=50)
        self.assertEqual(proc.returncode, 0, proc.stderr[-1500:].replace(token, '[fixture]'))
        result = json.loads(proc.stdout)
        self.assertCountEqual(result['created'], ['skills', 'commands', 'plugins', 'mcp', 'hooks', 'subagents'])
        self.assertEqual(result['blocked'], 5)
        self.assertEqual(result['mirror'], 'sample-echo@desk-market')
        states = sender.call('deviceSyncState', 'getDeviceSyncStates')
        self.assertEqual(states['before-sync']['lastResult'], 'partial')
        self.assertEqual(states['after-sync']['lastResult'], 'success')
        self.assertEqual((local / 'AGENTS.md').read_text(), 'Only for the private fixture.\n')
        self.assertTrue((local / 'commands/native-import.md').is_file())
        remote = Path(target.server.data_root) / 'features' / '.gloom'
        persisted = json.loads((remote / 'cli/config.json').read_text())
        self.assertFalse(persisted['mcp']['servers']['natsum-disabled']['enabled'])
        self.assertFalse(persisted['hooks']['events']['PreToolUse'][0]['hooks'][0]['enabled'])
        for source, content in files.items():
            if source.name == 'config.json':
                continue
            self.assertEqual((remote / source.relative_to(local)).read_text(), content)
        print(json.dumps(result))

    def test_browser_import_is_not_a_desktop_call(self):
        target = self.owner()
        for name, method in [('skillSync', 'importSyncItems'), ('pluginSync', 'importSyncItems'),
                             ('pluginSync', 'importMarketplaceSourceArchive'), ('userConfigSync', 'importSyncItems'),
                             ('mcpSync', 'importSyncItems'), ('settingsSync', 'importSelected')]:
            status, body = target.request('gloom', dict(service=name, method=method, args=[]))
            self.assertEqual((status, body['error']['code']), (403, 'desktop_only'), name)
