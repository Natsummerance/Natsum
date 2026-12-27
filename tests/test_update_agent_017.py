"""Private updater fixtures. No network, LaunchAgent, mount or installed app access."""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import zipfile

import update_agent as agent


def release():
    tag = 'v0.2.17'
    names = ['SHA256SUMS.txt', 'Natsum-0.2.17-macOS-arm64.dmg']
    return dict(tag_name=tag, html_url=agent.RELEASES+'/tag/'+tag, draft=False, prerelease=False,
                assets=[dict(name=name, state='uploaded',
                             browser_download_url=agent.RELEASES+'/download/'+tag+'/'+name)
                        for name in names])


def bundle(app, version='0.2.16', build='28'):
    res = app/'Contents/Resources'
    for executable in (app/agent.PYTHON, app/'Contents/MacOS/Natsum'):
        executable.parent.mkdir(parents=True, exist_ok=True)
        executable.touch(mode=0o755)
    (app/'Contents/Info.plist').write_bytes(plistlib.dumps(dict(
        CFBundleExecutable='Natsum', CFBundlePackageType='APPL', CFBundleIdentifier=agent.BUNDLE,
        CFBundleVersion=build, CFBundleShortVersionString=version)))
    with zipfile.ZipFile(res/'core.zip', 'w') as archive:
        archive.writestr('backend/natsum-version.json', json.dumps(dict(version=version, build=build)))
        archive.writestr(agent.SERVICE+'/update_agent.py', 'fixture')
        archive.writestr(agent.SERVICE+'/'+agent.SCRIPT, '#!/bin/sh\nexit 0\n')
    (res/'kernels.tgz').write_bytes(b'fixture')
    for name in ('core.zip', 'kernels.tgz'):
        (res/name).with_suffix('.sha256').write_text(agent._digest(res/name)+'  '+name)
    return res


class UpdateAgent(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='natsum-update-test-')
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.root = self.home/'Library/Application Support/Natsum'
        self.root.mkdir(parents=True)
        self.app = self.home/'Applications/Natsum.app'
        self.res = bundle(self.app)
        self.enterContext(patch.object(agent, 'APP', self.app))
        self.command = self.enterContext(patch.object(agent, '_command', return_value=b''))
        self.enterContext(patch.dict(os.environ, HOME=str(self.home), NATSUM_DATA_ROOT=str(self.root),
                                     NATSUM_SERVICES_CONFIG=str(self.root/'desktop.json')))

    def test_foreign_interpreter_or_system_never_installs(self):
        for system in ('linux', 'win32'):
            with patch.object(sys, 'platform', system):
                agent.ensure_update_agent(self.root)
        with patch.object(sys, 'platform', 'darwin'), patch.object(os, 'uname', create=True,
                return_value=SimpleNamespace(machine='arm64')), patch.object(sys, 'executable', '/opt/python'):
            agent.ensure_update_agent(self.root)
        self.command.assert_not_called()
        self.assertFalse((self.root/'updates').exists())

    def test_source_and_stale_services_do_not_install_a_global_agent(self):
        source = self.root/'versions'/agent._runtime(self.res)/agent.SERVICE
        source.mkdir(parents=True)
        module = source/'update_agent.py'
        module.write_text('fixture')
        self.enterContext(patch.object(agent, '_installed_root', return_value=self.root))
        agent.ensure_update_agent(self.root)
        with patch.object(agent, '__file__', str(module)), patch.object(sys, 'argv', [str(source/'service.py')]):
            agent.ensure_update_agent(self.home/'temporary')
            with patch.object(agent, '_runtime', return_value='stale'):
                agent.ensure_update_agent(self.root)
            self.command.assert_not_called()
            agent.ensure_update_agent(self.root)
            agent.ensure_update_agent(self.root)
        plist = self.home/'Library/LaunchAgents'/(agent.LABEL+'.plist')
        config = plistlib.loads(plist.read_bytes())
        self.assertTrue(config['RunAtLoad'])
        self.assertEqual(config['StartCalendarInterval'], dict(Hour=4, Minute=0))
        self.assertEqual(config['ProgramArguments'], ['/bin/sh', str(self.root/'updates'/agent.SCRIPT)])
        self.assertEqual((self.root/'updates'/agent.SCRIPT).read_text(), '#!/bin/sh\nexit 0\n')

    def test_only_exact_official_stable_release_and_unprefixed_asset(self):
        metadata = release()
        version, filename, assets = agent._release(metadata, '0.2.16')
        self.assertEqual(version, '0.2.17')
        self.assertTrue(assets[filename]['browser_download_url'].endswith(
            '/download/v0.2.17/Natsum-0.2.17-macOS-arm64.dmg'))
        self.assertIsNone(agent._release(metadata, '0.2.17'))
        self.assertIsNone(agent._release(metadata, '0.3.0'))
        for value in (dict(tag_name='0.2.17'), dict(draft=True), dict(prerelease=True),
                      dict(assets=[]), dict(html_url='https://example.invalid/other')):
            with self.assertRaises(ValueError):
                agent._release(dict(metadata, **value), '0.2.16')
        for version in ('v0.2.17-rc1', 'v0.2.17/other', 'v0.02.17', 'v0.2'):
            with self.assertRaises(ValueError):
                agent._release(dict(metadata, tag_name=version, html_url=agent.RELEASES+'/tag/'+version), '0.2.16')
        metadata['assets'][1]['browser_download_url'] = 'https://example.invalid/file'
        with self.assertRaises(ValueError):
            agent._release(metadata, '0.2.16')

    def test_checksum_and_asset_digest_are_required_to_match(self):
        _, filename, assets = agent._release(release(), '0.2.16')
        digest = hashlib.sha256(b'fixture').hexdigest()
        line = digest+'  '+filename+'\n'
        for invalid in ('', line+line, line.replace(filename, 'other'), '0  '+filename):
            with self.assertRaises(ValueError):
                agent._checksum(invalid, filename)
        files = {'SHA256SUMS.txt': line.encode(), filename: b'fixture'}
        for name, row in assets.items():
            row['size'] = len(files[name])
        self.enterContext(patch.object(agent, '_download',
            side_effect=lambda url, path, limit: path.write_bytes(files[path.name])))
        self.assertEqual(agent._artifact(self.root, filename, assets).read_bytes(), b'fixture')
        files[filename] = b'changed'
        with self.assertRaises(ValueError):
            agent._artifact(self.root, filename, assets)
        files[filename] = b'fixture'
        assets[filename]['digest'] = 'sha256:'+'0'*64
        with self.assertRaises(ValueError):
            agent._artifact(self.root, filename, assets)

    def test_wrong_version_signature_or_payload_never_installs(self):
        self.assertEqual(agent._verify(self.app, '0.2.16'), 28)
        with self.assertRaises(ValueError):
            agent._verify(self.app, '0.2.17')
        self.command.side_effect = subprocess.CalledProcessError(1, 'codesign')
        with self.assertRaises(subprocess.CalledProcessError):
            agent._verify(self.app, '0.2.16')
        self.command.side_effect = None
        (self.res/'kernels.tgz').write_bytes(b'broken')
        with self.assertRaises(ValueError):
            agent._verify(self.app, '0.2.16')

    def test_running_app_or_detached_server_defers_install(self):
        self.command.return_value = f'  900 {self.app}/Contents/MacOS/Natsum\n'.encode()
        self.assertTrue(agent._running(self.root))
        (self.root/'process.json').write_text('{"pid": 777}')
        self.command.return_value = b'  777 /bin/python\n'
        self.assertTrue(agent._running(self.root))
        self.command.return_value = f'{os.getpid()} {self.app}/{agent.PYTHON}\n'.encode()
        self.assertFalse(agent._running(self.root))

    @unittest.skipUnless(sys.platform == 'darwin', 'Darwin filesystem exchange')
    def test_real_swap_and_rollback_after_failed_final_verification(self):
        updates = self.root/'updates'
        updates.mkdir()
        mounts = []
        def command(args, **options):
            if args[:2] == ['/usr/bin/hdiutil', 'attach']:
                self.assertIn('-readonly', args)
                mounts.append(args[args.index('-mountpoint')+1])
            if args[:2] == ['/usr/bin/hdiutil', 'detach']:
                self.assertEqual(args[2], mounts.pop())
            if args[0] == '/usr/bin/ditto':
                bundle(args[-1], '0.2.17', '29')
            return b''
        self.command.side_effect = command
        self.enterContext(patch.object(Path, 'is_mount', lambda path: path in mounts))
        old = agent._bundle(self.app)
        verify = agent._verify
        def fail_final(app, version):
            if app == self.app:
                raise ValueError('failed post-exchange check')
            return verify(app, version)
        with patch.object(agent, '_verify', side_effect=fail_final), self.assertRaisesRegex(ValueError, 'post-exchange'):
            agent._install(self.root, self.home/'fixture.dmg', '0.2.17', old)
        self.assertEqual(agent._bundle(self.app), old)
        with patch.object(agent, '_running', return_value=True):
            self.assertFalse(agent._install(self.root, self.home/'fixture.dmg', '0.2.17', old))
        self.assertEqual(agent._bundle(self.app), old)
        self.assertTrue(agent._install(self.root, self.home/'fixture.dmg', '0.2.17', old))
        self.assertEqual(agent._bundle(self.app), ('0.2.17', 29))
        self.assertEqual(list(self.app.parent.iterdir()), [self.app])
        self.assertEqual(list(updates.iterdir()), [])
        self.assertFalse(mounts)
