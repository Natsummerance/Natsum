"""Distribution archives and their bundled runtimes must work after install."""
from pathlib import Path
import json
import os
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'packaging/portable_python.py'
helpers = runpy.run_path(str(TOOL))


class DesktopCore(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'Requires POSIX permission bits')
    def test_deb_runtime_is_usable_by_non_root_after_a_private_build(self):
        sys.path.insert(0, str(ROOT / 'packaging'))
        try:
            tar_tree = runpy.run_path(str(ROOT / 'packaging/release.py'))['tar_tree']
        finally:
            sys.path.pop(0)
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / 'data'
            app = data / 'opt/natsum'
            binary = app / 'resources/python/bin/python3.13'
            binary.parent.mkdir(parents=True)
            binary.parent.chmod(0o700)
            for path, mode in ((binary, 0o700), (app / 'resources/kernels.tgz', 0o600),
                               (app / 'chrome-sandbox', 0o755)):
                path.touch()
                path.chmod(mode)
            output = Path(tmp) / 'data.tar.gz'
            for installed in (True, False):
                tar_tree(data, output, installed=installed)
                with tarfile.open(output) as tar:
                    entries = {i.name.removeprefix('./opt/natsum/'): i for i in tar}
                self.assertEqual(entries['resources/python/bin'].mode, 0o755 if installed else 0o700)
                self.assertEqual(entries['resources/python/bin/python3.13'].mode, 0o755 if installed else 0o700)
                self.assertEqual(entries['resources/kernels.tgz'].mode, 0o644 if installed else 0o600)
                self.assertEqual(entries['chrome-sandbox'].mode, 0o4755 if installed else 0o755)
                self.assertTrue(all(e.uid == e.gid == 0 for e in entries.values()))

    def test_help_and_invalid_options_leave_the_staged_core_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            core = Path(tmp) / 'core.zip'
            core.write_bytes(b'previous complete core')
            for option, expected in (('--help', 0), ('--electro', 2)):
                result = subprocess.run([sys.executable, '-B', ROOT/'packaging/core.py',
                                         '--core-dir', tmp, option], capture_output=True)
                self.assertEqual(result.returncode, expected)
                self.assertEqual(core.read_bytes(), b'previous complete core')
                self.assertFalse((core.parent/'core.sha256').exists())

    def test_web_core_cannot_pass_for_desktop_and_stale_scripts_are_rejected(self):
        verify = runpy.run_path(str(ROOT / 'packaging/core.py'))['verify_archive']
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / 'core.zip'
            renderer = root / 'page.html'
            module = root / 'croner.js'
            renderer.write_text('<html></html>')
            module.write_text('export default 1')
            members = {'assets/electron/natsum.html': renderer, 'node_modules/croner/dist/croner.js': module}
            with zipfile.ZipFile(path, 'w') as archive:
                archive.write(renderer, 'assets/electron/natsum.html')
            with self.assertRaisesRegex(ValueError, '1 missing'):
                verify(path, members)
            with zipfile.ZipFile(path, 'a') as archive:
                archive.write(module, 'node_modules/croner/dist/croner.js')
            verify(path, members)
            module.write_text('export default 2')
            with self.assertRaisesRegex(ValueError, 'Stale core member'):
                verify(path, members)
            with zipfile.ZipFile(path, 'a') as archive:
                archive.writestr('leftover.tmp', 'no')
            with self.assertRaisesRegex(ValueError, '1 extra'):
                verify(path, members)


class PortableRuntime(unittest.TestCase):
    def test_rejects_framework_launcher_without_bundled_stdlib(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'source'
            binary = src / 'bin/python3.13'
            binary.parent.mkdir(parents=True)
            binary.touch()
            final = Path(tmp) / 'target'
            with self.assertRaisesRegex(ValueError, 'standalone'):
                helpers['stage_python'](src, final)
            self.assertFalse(final.exists())

    def test_never_overwrites_an_existing_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'existing'
            target.mkdir()
            with self.assertRaises(FileExistsError):
                helpers['stage_python'](Path(sys.prefix), target)
            self.assertTrue(target.is_dir())

    def test_config_uses_the_current_interpreter_after_moving(self):
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp) / 'build source'
            stdlib = Path(tmp) / 'moved copy'
            stdlib.mkdir()
            config = stdlib / '_sysconfigdata__darwin_darwin.py'
            config.write_text('build_time_vars = ' + repr({'BINDIR': str(prefix / 'bin'), 'N': 3}))
            helpers['relocate_config'](stdlib, prefix)
            self.assertNotIn(str(prefix), config.read_text())
            self.assertEqual(runpy.run_path(str(config))['build_time_vars'],
                             {'BINDIR': str(Path(sys.base_prefix) / 'bin'), 'N': 3})

    @unittest.skipUnless(sys.platform == 'darwin' and os.getenv('NATSUM_TEST_PORTABLE_RESOURCES'),
                         'Set NATSUM_TEST_PORTABLE_RESOURCES to a staged Mac Resources directory')
    def test_isolated_python_survives_moving_and_does_not_need_homebrew(self):
        resources = Path(os.environ['NATSUM_TEST_PORTABLE_RESOURCES']).resolve(strict=True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / '移动后的应用目录' / 'Contents' / 'Resources' / 'python'
            shutil.copytree(resources / 'python', root, symlinks=True)
            command = [root / 'bin/python3.13', '-I', '-B', TOOL, '--check']
            env = {'HOME': tmp, 'PATH': '/usr/bin:/bin', 'PYTHONHOME': '/nonexistent',
                   'PYTHONPATH': '/nonexistent'}
            valid = subprocess.run([*command, root], cwd=tmp, env=env, check=True,
                                   capture_output=True, timeout=20)
            self.assertTrue(json.loads(valid.stdout)['python'].startswith('3.13.'))
            wrong = subprocess.run([*command, resources / 'python'], cwd=tmp, env=env,
                                   capture_output=True, timeout=20)
            self.assertNotEqual(wrong.returncode, 0)
            self.assertIn(b'different installation', wrong.stderr)
            alias = root / 'bin/python3'
            alias.unlink()
            alias.symlink_to(resources / 'python/bin/python3.13')
            stale = subprocess.run([*command, root], cwd=tmp, env=env,
                                   capture_output=True, timeout=20)
            self.assertNotEqual(stale.returncode, 0)
            self.assertIn(b'relative interpreter link', stale.stderr)
            self.assertFalse(list(root.rglob('__pycache__')))
