"""Exercise on-demand skill catalogs using Git and a real disposable ZCode registry."""
from pathlib import Path
import json
import os
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend/natsum-service'))
import github_skills as catalog
from native_control import ZCodeControl
from omlx import ModelError

OWN, OPENAI, ANTHROPIC, VERCEL = catalog.COLLECTIONS
TEXT = b'---\nname: first\ndescription: >\n  Read the local\n  reference\n---\nHello.\n'


def contents(repo, title='first'):
    """Use actual Git object ids and pack reader, without networking."""
    repo.run('init', '--bare', '-q', '--template=')

    def blob(body):
        return repo.run('hash-object', '-w', '--stdin', stdin=body).strip().decode('ascii')

    def tree(entries):
        return repo.run('mktree', stdin=''.join(entries).encode('utf-8')).strip().decode('ascii')

    def file(name, body, mode='100644'):
        return f'{mode} blob {blob(body)}\t{name}\n'

    child = tree([file('SKILL.md', TEXT.replace(b'first', b'second'))])
    parent = tree([file('SKILL.md', TEXT.replace(b'first', title.encode())),
                   file('reference.txt', b'Only data.\n'), file('link', b'../../README.md', '120000'),
                   f'040000 tree {child}\tsecond\n'])
    return tree([file('README.md', b'Metadata'), file('.mcp.json', b'{}'), f'040000 tree {parent}\tfirst\n'])


class GithubSkills(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='catalog-')
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name).resolve()
        self.workspace = str(self.data / 'work')
        os.mkdir(self.workspace)
        self.closed = threading.Event()

    def control(self):
        manager = ZCodeControl(self.data, self.workspace, lambda frame: None)
        self.addCleanup(manager.close)
        root = {'workspacePath': self.workspace, 'workspaceKey': self.workspace}

        def call(method, **params):
            return manager.request('plugins/' + method, {'workspace': root, **params})
        return call

    def test_exact_sources_no_startup_fetch(self):
        for s in catalog.COLLECTIONS:
            for text in (s.repo, s.url + '/', s.url + '.git'):
                self.assertTrue(s.matches(text))
            for text in (s.url + '/other', s.url + '?x', 'file:///skills', 'local/skills', s.url + '#test'):
                self.assertFalse(s.matches(text))
        with patch.object(catalog.Repository, 'fetch', side_effect=AssertionError):
            act = self.control()
            self.assertNotIn(OWN.id, [row['id'] for row in act('overview')['marketplaces']])
            self.assertFalse((self.data / 'github-skill-sources').exists())

    @unittest.skipIf(os.name == 'nt', 'Windows uses named pipes')
    def test_management_connection_with_long_temp_path(self):
        path = self.data / ('测试目录' * 12)
        path.mkdir()
        with patch.dict(os.environ, TMPDIR=str(path)):
            control = ZCodeControl(self.data, self.workspace, lambda frame: None)
            try:
                folder = Path(control._short_tmp.name)
                self.assertEqual(folder.stat().st_mode & 0o777, 0o700)
                result = control.request('plugins/overview', {
                    'workspace': {'workspacePath': self.workspace, 'workspaceKey': self.workspace},
                    'configScope': 'user',
                })
                self.assertIn('marketplaces', result)
                self.assertEqual(os.environ['TMPDIR'], str(path))
            finally:
                control.close()
            self.assertFalse(folder.exists())
            self.assertTrue(path.is_dir())

    def test_official_source_uses_bundled_git_without_changing_other_sources(self):
        adapter = catalog.GithubSkills(self.data)
        path = self.data / 'kernel-homes/zcode/plugins/known_marketplaces.json'
        path.parent.mkdir(parents=True)
        default = dict(id='claude-plugins-official', source=dict(catalog._CLAUDE_SOURCE), pluginCount=123)
        custom = dict(id='mine', source=dict(catalog._CLAUDE_SOURCE), description='keep')
        pinned = dict(default, source=dict(catalog._CLAUDE_SOURCE, ref='main'))
        for entry in (pinned, dict(default, source={'source':'github', 'repo':'other/plugins'})):
            original = json.dumps(dict(version=1, marketplaces=[entry, custom])).encode()
            path.write_bytes(original)
            adapter._official_transport(default)
            self.assertEqual(path.read_bytes(), original)
        raw = dict(version=1, marketplaces=[custom, default])
        path.write_text(json.dumps(raw), encoding='utf-8')
        adapter._official_transport(default)
        self.assertEqual(json.loads(path.read_bytes()), dict(version=1, marketplaces=[
            custom, dict(default, source=dict(catalog._CLAUDE_SOURCE,
                          sparsePaths=['.claude-plugin', 'plugins', 'external_plugins']))]))
        with patch.object(catalog, '_write', side_effect=AssertionError):
            adapter._official_transport(default)
            adapter._official_transport(custom)

    def test_relative_paths_and_resource_limits(self):
        for name in ['../a', '/root', 'x\\abs', 'C:/box', 'x/.git/obj', 'con.txt', 'a./NUL', 'bad\x01']:
            with self.assertRaises(ModelError):
                catalog._validate_path(name)
        record = ('f'*40, 25, False)
        for rows in ({'a/SKILL.md': ('0'*40, catalog._MAX_FILE+1, False)},
                     {'a/SKILL.md': record, 'a/File': record, 'a/file': record}, {}):
            with self.assertRaises(ModelError):
                catalog._groups(rows)

    def test_nested_skills_no_checkout_and_no_hooks(self):
        repo = catalog.Repository(self.data, OWN, self.closed)
        target = self.data / 'market'
        with patch.object(catalog.Repository, 'fetch', contents):
            commit, count = catalog.build_marketplace(repo, target)
        self.assertEqual(count, 2)
        self.assertEqual(len(commit), 40)
        self.assertFalse((target / '.mcp.json').exists())
        skill = target / 'plugins/first/skills/first'
        self.assertEqual({p.name for p in skill.iterdir()}, {'SKILL.md', 'reference.txt'})
        self.assertFalse(any(p.is_symlink() for p in target.rglob('*')))
        self.assertEqual((skill / 'SKILL.md').read_bytes(), TEXT)
        manifest = json.loads((target / 'plugins/first/.claude-plugin/plugin.json').read_bytes())
        self.assertEqual(manifest['description'], 'Read the local reference')
        self.assertTrue((target / 'plugins/second/skills/second/SKILL.md').is_file())

    def test_native_install_refresh_offline_rollback_remove(self):
        act = self.control()
        with patch.object(catalog.Repository, 'fetch', contents):
            added = act('marketplace/add', source=OWN.repo)['marketplace']
            self.assertEqual(added['source'], {'source': 'github', 'repo': OWN.repo})
            self.assertEqual(added['pluginCount'], 2)
            plugin_id = 'first@' + OWN.id
            installed = act('install', pluginName='first', marketplace=OWN.id, scope='user')
            self.assertEqual(len(installed['installedPlugins']), 1)
            self.assertTrue(act('setEnabled', pluginId=plugin_id, enabled=True, scope='user')['enabled'])
            self.assertIn(plugin_id, {r['pluginId'] for r in act('referenceCatalog')['plugins']})
            self.assertEqual(act('marketplace/update', marketplace=OWN.id)['diagnostics'], [])
        original = self.data / 'github-skill-sources' / OWN.id / '.natsum-github.json'
        before = original.read_bytes()
        with patch.object(catalog.Repository, 'fetch', side_effect=ModelError(502, 'offline', 'offline')):
            with self.assertRaises(ModelError):
                act('marketplace/update', marketplace=OWN.id)
        self.assertEqual(original.read_bytes(), before)
        self.assertTrue(act('describe', pluginName='first', marketplace=OWN.id)['components'])
        self.assertEqual(act('marketplace/remove', marketplace=OWN.id)['diagnostics'], [])
        self.assertFalse(original.parent.exists())
        self.assertIn(plugin_id, {r['pluginId'] for r in act('referenceCatalog')['plugins']})
        act('uninstall', pluginId=plugin_id, removeCache=True)

    def test_user_directory_never_replaced(self):
        act = self.control()
        other = self.data / 'github-skill-sources' / OWN.id
        other.mkdir(parents=True)
        note = other / 'keep'
        note.write_text('user', encoding='utf-8')
        with self.assertRaises(ModelError):
            act('marketplace/add', source=OWN.url)
        self.assertEqual(note.read_text(encoding='utf-8'), 'user')

    def test_cancelled_fetch_has_no_visible_catalog(self):
        repo = catalog.Repository(self.data, OWN, self.closed)
        self.closed.set()
        with self.assertRaisesRegex(ModelError, '取消'):
            repo.fetch()
        self.assertEqual([p.name for p in self.data.iterdir()], ['work'])


@unittest.skipUnless(os.environ.get('NATSUM_LIVE_GITHUB_CATALOG') == '1', 'explicit public network check')
class PublicCatalog(unittest.TestCase):
    setUp = GithubSkills.setUp
    control = GithubSkills.control

    def test_public_sources(self):
        act = self.control()
        for source, name in zip(catalog.COLLECTIONS, ('weekly-report-creator', 'screenshot',
                                                      'algorithmic-art', 'composition-patterns')):
            row = act('marketplace/add', source=source.repo)['marketplace']
            self.assertGreater(row['pluginCount'], 0)
            self.assertTrue(act('describe', pluginName=name, marketplace=source.id)['components'])
            self.assertFalse(act('marketplace/remove', marketplace=source.id)['diagnostics'])
            print(source.repo, row['pluginCount'], flush=True)
        added = act('marketplace/add', source='obra/superpowers-marketplace')
        self.assertTrue(added.get('marketplace', {}).get('pluginCount'), added.get('diagnostics'))
        print('superpowers-marketplace', added['marketplace']['pluginCount'], flush=True)
        refreshed = act('marketplace/update', marketplace='claude-plugins-official')
        self.assertTrue(refreshed.get('marketplaces'), refreshed.get('diagnostics'))
        official = refreshed['marketplaces'][0]
        self.assertEqual(official['source']['sparsePaths'], catalog._CLAUDE_DIRS)
        print('claude-plugins-official', official['pluginCount'], flush=True)
        for market, name in (('superpowers-marketplace', 'superpowers'),
                             ('claude-plugins-official', 'code-review')):
            detail = act('describe', marketplace=market, pluginName=name)
            self.assertTrue(detail['components'], (market, detail.get('diagnostics')))
            print('native plugin', market, name, len(detail['components']), flush=True)


if __name__ == '__main__':
    unittest.main()
