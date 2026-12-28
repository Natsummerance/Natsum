"""Offline checks for desktop CA selection and Unicode Windows profiles."""
import os
from pathlib import Path
import runpy
import ssl
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


class BundledTrustTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='natsum-证书 验收-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        with patch.object(Path, 'home', return_value=self.root), patch.dict(
            os.environ, HOME=temp.name, LOCALAPPDATA=temp.name, XDG_DATA_HOME=temp.name
        ):
            self.launcher = runpy.run_path(str(ROOT / 'packaging/desktop.py'))
        self.configure = self.launcher['configure_bundled_trust']
        self.target = self.launcher['TARGET']
        self.pem = self.root / 'runtime/py-services' / (
            self.target + '-cp%d%d' % sys.version_info[:2]
        ) / 'certifi/cacert.pem'
        self.pem.parent.mkdir(parents=True)

    def test_explicit_trust_and_native_store_take_precedence(self):
        for variable in ['SSL_CERT_FILE', 'SSL_CERT_DIR']:
            requested = {variable: str(self.root / 'private roots')}
            env = dict(requested)
            with patch('ssl.create_default_context', side_effect=AssertionError('explicit trust')):
                self.configure(env, self.root)
            self.assertEqual(env, requested)
        with patch('ssl.create_default_context') as context:
            context.return_value.cert_store_stats.return_value = {'x509_ca': 1}
            env = {}
            self.configure(env, self.root)
            self.assertEqual(env, {})

    @staticmethod
    def strict_empty():
        # A machine with no CA package still requires certificates and checks the hostname.
        return ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)

    def test_unverified_bundle_is_never_accepted(self):
        self.pem.write_bytes(b'not the pinned CA set')
        with patch('ssl.create_default_context', side_effect=self.strict_empty):
            env = {}
            self.configure(env, self.root)
        self.assertEqual(env, {})

    def test_verified_bundle_and_unicode_windows_loader(self):
        source = ROOT / 'runtime/py-services/darwin-arm64-cp313/certifi/cacert.pem'
        if not source.is_file():
            self.skipTest('Prepare the pinned desktop account runtime for offline CA integration')
        self.pem.write_bytes(source.read_bytes())
        real = ssl.create_default_context
        env = {}
        with patch('ssl.create_default_context', side_effect=lambda **options:
                   real(**options) if options else self.strict_empty()):
            self.configure(env, self.root)
        self.assertEqual(env, {'SSL_CERT_FILE': str(self.pem)})
        import local_services
        target = local_services.parse_endpoint('https://ai.iphone5.cn', allow_remote=True)
        with patch.dict(os.environ, env), patch.object(local_services, 'WINDOWS', True), \
                patch('ssl.create_default_context', side_effect=self.strict_empty):
            conn = local_services.connection(target)
            self.addCleanup(conn.close)
            self.assertEqual(conn._context.verify_mode, ssl.CERT_REQUIRED)
            self.assertTrue(conn._context.check_hostname)
            self.assertGreater(conn._context.cert_store_stats()['x509_ca'], 0)


if __name__ == '__main__':
    unittest.main()
