"""Upgrade checks use only a disposable portable directory."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tarfile
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
import install_cached


def example(directory,version):
    res=directory/'resources'
    (res/'app').mkdir(parents=True)
    for name in ('natsum','chrome-sandbox'):
        path=directory/name
        path.write_bytes(b'fixture')
        path.chmod(0o755)
    (res/'portable-linux').write_text(version+'\n')
    (res/'app/package.json').write_text(json.dumps({'version':version,'name':'natsum'}))
    for name,suffix in (('core','zip'),('kernels','tgz')):
        blob=(name+version).encode()
        (res/f'{name}.{suffix}').write_bytes(blob)
        (res/f'{name}.sha256').write_text(hashlib.sha256(blob).hexdigest())
    files=[item.relative_to(directory).as_posix() for item in directory.rglob('*')]
    (res/'distribution.json').write_text(json.dumps({'version':version,'files':files}))


@unittest.skipIf(os.name=='nt','Windows uses the NSIS upgrade path')
class PortableInstall(unittest.TestCase):
    def setUp(self):
        self.root=Path(self.enterContext(TemporaryDirectory())).resolve()
        self.app=self.root/'可移动应用'
        self.data=self.root/'.natsum'
        self.data.mkdir()
        (self.data/'keep').write_bytes(b'local')
        self.payload=self.root/'download.tar.gz'
        example(self.app,'0.2.20')
        self.candidate=self.root/'test'
        example(self.candidate,'0.2.21')

    def archive(self):
        with tarfile.open(self.payload,'w:gz') as pack:pack.add(self.candidate,arcname='Natsum')
        return self.payload

    def test_payload_must_be_verified_in_place(self):
        file=self.archive()
        data=file.read_bytes()
        expected=hashlib.sha256(data).hexdigest()
        install_cached.check_payload(file,expected,len(data))
        for digest,size in ((expected,len(data)-1),('0'*64,len(data))):
            with self.assertRaises(ValueError):install_cached.check_payload(file,digest,size)
        renamed=self.root/'link'
        renamed.symlink_to(file)
        with self.assertRaises(ValueError):install_cached.check_payload(renamed,expected,len(data))
        renamed.unlink()
        renamed.hardlink_to(file)
        with self.assertRaises(ValueError):install_cached.check_payload(file,expected,len(data))

    def test_portable_rejects_unowned_paths_or_changed_archives(self):
        self.assertEqual(install_cached.portable_identity(self.app),'0.2.20')
        extra=self.app/'项目'
        extra.write_text('user')
        with self.assertRaises(ValueError):install_cached.upgrade_portable(self.app,self.data,self.archive(),'0.2.21')
        self.assertEqual(extra.read_text(),'user')
        extra.unlink()
        (self.candidate/'resources/kernels.tgz').write_bytes(b'tampered')
        with self.assertRaisesRegex(ValueError,'runtime archive'):
            install_cached.upgrade_portable(self.app,self.data,self.archive(),'0.2.21')
        self.assertEqual(install_cached.portable_identity(self.app),'0.2.20')
        self.assertFalse(install_cached.upgrade_portable(self.app,self.data,self.payload,'0.2.19'))
        self.assertEqual((self.data/'keep').read_bytes(),b'local')

    @unittest.skipUnless(sys.platform=='linux','Native Linux RENAME_EXCHANGE')
    def test_installs_atomically_and_retains_local_data(self):
        self.assertTrue(install_cached.upgrade_portable(self.app,self.data,self.archive(),'0.2.21'))
        self.assertEqual(install_cached.portable_identity(self.app),'0.2.21')
        self.assertEqual((self.data/'keep').read_bytes(),b'local')


if __name__=='__main__':unittest.main()
