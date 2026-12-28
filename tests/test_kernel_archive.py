"""Private, resumable Claude package installation. No network or user configuration."""
from hashlib import sha512
from io import BytesIO
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend/natsum-service'))
import kernel_archive as archive
import kernel_install as install


class Archive(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.body = b'abcdefghijk'
        self.digest = sha512(self.body).digest()
        self.url = 'https://registry.npmjs.org/package.tgz'
        self.deadline = time.monotonic() + 30

    def test_lock_covers_all_targets(self):
        for platform in ('darwin-arm64', 'darwin-x64', 'win32-x64', 'linux-x64', 'linux-arm64'):
            url, digest = archive.package(install.MANIFEST, platform)
            self.assertIn('https://registry.npmjs.org/@anthropic-ai/claude-agent-sdk-' + platform, url)
            self.assertEqual(len(digest), 64)
        lock = json.loads((install.MANIFEST / 'package-lock.json').read_bytes())
        row = lock['packages']['node_modules/@anthropic-ai/claude-agent-sdk-win32-x64']
        for field, bad in [('resolved', 'https://example.org/package.tgz'), ('integrity', 'sha512-YQ==')]:
            previous = row[field]
            row[field] = bad
            (self.home / 'package-lock.json').write_text(json.dumps(lock))
            with self.assertRaises(ValueError):
                archive.package(self.home, 'win32-x64')
            row[field] = previous

    def test_exact_range_and_length(self):
        for header, data, status, error in [
            ('bytes 0-2/11', b'abc', 206, ValueError), ('bytes 1-3/11', b'bcd', 200, ValueError),
            ('bytes 1-3/3', b'bcd', 206, ValueError), ('bytes 1-3/9999999999', b'bcd', 206, ValueError),
            ('bytes 1-3/11', b'bc', 206, OSError), ('bytes 1-3/11', b'bcde', 206, OSError),
            ('bytes 1-3/11', b'bcd', 206, None),
        ]:
            response = BytesIO(data)
            response.status, response.url = status, self.url
            response.headers = {'Content-Range': header}
            with patch.object(archive, 'build_opener') as opener:
                opener.return_value.open.return_value = response
                args = (None, self.url, 1, 3, self.deadline, archive.Event())
                if error:
                    with self.assertRaises(error):
                        archive.download_range(*args)
                else:
                    self.assertEqual(archive.download_range(*args), (11, b'bcd'))
                self.assertEqual(opener.return_value.open.call_args.args[0].get_header('Range'), 'bytes=1-3')

    def fetch(self):
        with patch.object(archive, 'package', return_value=(self.url, self.digest)), \
                patch.object(archive, 'CHUNK', 4):
            return archive.fetch(self.home, self.home, 'test', self.deadline)

    def part(self, context, url, start, end, deadline, stopped):
        return len(self.body), self.body[start:end + 1]

    def test_interrupted_selection_resumes_and_reuses_verified_bytes(self):
        parts = self.home / ('claude-' + self.digest.hex()[:32] + '.parts')
        parts.mkdir()
        (parts / '0').write_bytes(self.body[:4])
        (parts / '1.tmp').write_bytes(b'ef')
        with patch.object(archive, 'download_range', side_effect=self.part) as download:
            result = self.fetch()
            self.assertCountEqual([c.args[2:4] for c in download.call_args_list], [(0, 0), (4, 7), (8, 10)])
            self.assertFalse(parts.exists())
            self.assertEqual(result.read_bytes(), self.body)
            download.reset_mock()
            self.assertEqual(self.fetch(), result)
            download.assert_not_called()
            result.write_bytes(b'x' * len(self.body))
            self.assertEqual(self.fetch().read_bytes(), self.body)
            self.assertEqual(download.call_count, 4)

    def test_corruption_is_never_promoted_and_next_try_recovers(self):
        parts = self.home / ('claude-' + self.digest.hex()[:32] + '.parts')
        parts.mkdir()
        (parts / '1').write_bytes(b'xxxx')
        (parts / 'other').write_bytes(b'keep')
        with patch.object(archive, 'download_range', side_effect=self.part):
            with self.assertRaisesRegex(ValueError, 'checksum'):
                self.fetch()
            self.assertFalse(list(self.home.glob('*.tgz')))
            self.assertEqual(self.fetch().read_bytes(), self.body)
            self.assertEqual((parts / 'other').read_bytes(), b'keep')

    def test_expired_budget_does_not_open_a_connection(self):
        with patch.object(archive, 'build_opener') as opener:
            with self.assertRaises(TimeoutError):
                archive.download_range(None, self.url, 0, 0, 0, archive.Event())
            opener.assert_not_called()

    def check_install(self, prefetch):
        cli = self.home / 'lib/node_modules/npm/bin/npm-cli.js'
        cli.parent.mkdir(parents=True)
        cli.touch()
        tgz = self.home / 'new.tgz'
        if prefetch:
            tgz.write_bytes(self.body)
        lock = (install.MANIFEST / 'package-lock.json').read_bytes()

        def npm(cmd, **options):
            stage = options['cwd']
            self.assertEqual((stage / 'package-lock.json').read_bytes(), lock)
            self.assertIn('--ignore-scripts', cmd)
            self.assertEqual(cmd[cmd.index('--cache') + 1], str(self.home / 'npm-cache'))
            if cmd[2] == 'cache':
                self.assertIn('--offline', cmd)
                self.assertEqual(cmd[4], tgz)
            else:
                self.assertEqual(cmd[2], 'ci')
                binary = stage / install.BINARY
                binary.parent.mkdir(parents=True)
                binary.touch(mode=0o700)
            return SimpleNamespace(returncode=0)

        with patch.dict(os.environ, NATSUM_NPM_CLI=str(cli), NATSUM_KERNEL_HOME=str(self.home)), \
                patch.object(archive, 'fetch', return_value=tgz, side_effect=None if prefetch else ValueError()), \
                patch.object(install, 'attach_windows'), patch.object(install.subprocess, 'run', side_effect=npm) as calls:
            install.prepare('claude')
            install.prepare('claude')
            self.assertEqual(calls.call_count, 2 if prefetch else 1)
            self.assertFalse(tgz.exists())
            self.assertTrue((install.destination(self.home, install.MANIFEST) / install.BINARY).is_file())

    def test_seed_private_cache_without_modifying_lock(self):
        self.check_install(True)

    def test_proxy_without_ranges_uses_normal_npm_install(self):
        self.check_install(False)


if __name__ == '__main__':
    unittest.main()
