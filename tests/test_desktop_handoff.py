"""The launcher may inherit a live background worker, but not a foreign owner."""
from pathlib import Path
import json
import os
import runpy
import tempfile
import unittest
from unittest.mock import patch


class DesktopHandoffTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(prefix='natsum-desktop-')
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        with patch.object(Path,'home',return_value=self.home),patch.dict(os.environ,{'XDG_DATA_HOME':str(self.home)}):
            self.desktop=runpy.run_path(str(Path(__file__).resolve().parents[1]/'packaging/desktop.py'))

    def test_windows_short_directory_is_never_the_version_check(self):
        install = self.desktop['install_code']
        expected = 'b' * 64
        root = self.home / 'versions' / expected[:16]
        root.mkdir(parents=True)
        marker = root / '.natsum-runtime.json'
        with patch.dict(install.__globals__, {'WINDOWS': True, 'DATA': self.home}):
            marker.write_text(json.dumps({'version': expected[:16] + '0' * 48}))
            with self.assertRaisesRegex(ValueError, '版本不匹配'):
                install(('c'*64, 'd'*64, expected))
            marker.write_text(json.dumps({'version': expected}))
            self.assertEqual(install(('c'*64, 'd'*64, expected)), root)

    def test_only_dead_packaged_desktop_can_transfer(self):
        claim=self.desktop['reclaim_desktop']
        self.assertFalse(claim({},312))
        self.assertFalse(claim({'desktopPid':1},312))
        self.assertFalse(claim({'desktopPid':os.getpid()},312))
        self.assertFalse(claim({'desktopPid':99},None))
        with patch('os.kill',side_effect=PermissionError):self.assertFalse(claim({'desktopPid':99},312))
        with patch('os.kill',side_effect=ProcessLookupError) as check:
            self.assertTrue(claim({'desktopPid':99},312))
            check.assert_called_once_with(99,0)

    def test_record_is_atomic_private_and_failure_keeps_previous(self):
        path=self.home/'process.json'
        record=dict(pid=33,desktopPid=44,workspace='temporary')
        self.desktop['record_process'](path,record)
        self.assertEqual(path.stat().st_mode&0o077,0)
        with self.assertRaises(TypeError):self.desktop['record_process'](path,{'invalid':object()})
        self.assertEqual(json.loads(path.read_text()),record)
        self.assertFalse([p for p in self.home.iterdir() if p.is_file() and p!=path])
