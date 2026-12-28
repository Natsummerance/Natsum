"""Package upgrade, interruption and private per-machine state."""
import os
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from host_platform import claim_user_home


class HomeTest(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        base = Path(scratch.name)
        self.old = base / "old"
        self.root = base / "home" / ".natsum"
        self.old.mkdir()
        self.root.parent.mkdir()

    def test_upgrade_and_repeat(self):
        db = self.old / "natsum.sqlite"
        conn = sqlite3.connect(db)
        conn.execute("create table fixture (name text)")
        conn.execute("insert into fixture values ('唯一会话')")
        conn.commit()
        conn.close()
        for name in ['native-sessions', 'features', 'versions', 'updates', 'kernel-homes']:
            (self.old/name).mkdir()
            (self.old/name/'fixture').write_text(name)
        (self.old/'natsum.sqlite.runs-a1.lock').touch()
        (self.old/'unknown').touch()
        (self.root).mkdir(mode=0o700)
        (self.root/'knowledge').mkdir()
        for _ in range(2):
            self.assertEqual(claim_user_home(self.old,self.root),self.root)
            self.assertTrue((self.root/'knowledge').is_dir())
            self.assertTrue((self.root/'natsum.sqlite.runs-a1.lock').exists())
            for name in ['native-sessions','features','kernel-homes']:
                self.assertEqual((self.root/name/'fixture').read_text(),name)
            for name in ['versions','updates','unknown']:
                self.assertTrue((self.old/name).exists())
            self.assertFalse(db.exists())
            conn=sqlite3.connect(self.root/'natsum.sqlite')
            self.assertEqual(conn.execute("select * from fixture").fetchall(),[("唯一会话",)])
            conn.close()

    @unittest.skipIf(os.name == 'nt', "Windows uses junctions in native_release")
    def test_shared_plugins_and_instructions_survive_upgrade(self):
        import json
        old = self.old / 'kernel-homes/zcode/plugins'
        old.mkdir(parents=True)
        (old/'fixture').touch()
        source = self.old/'github-skill-sources/f'
        source.mkdir(parents=True)
        (old/'known_marketplaces.json').write_text(json.dumps({'path':str(source),'url':'https://example.org/'}))
        rel = 'native-sessions/fixture/abc/zcode/native-state/123/storage/cli/plugins'
        (self.old/rel).parent.mkdir(parents=True)
        (self.old/rel).symlink_to(old, target_is_directory=True)
        owned = 'features/.gloom/AGENTS.md'
        (self.old/owned).parent.mkdir(parents=True)
        (self.old/owned).write_text('fixture')
        config = 'kernel-homes/zcode/.zcode/AGENTS.md'
        (self.old/config).parent.mkdir()
        (self.old/config).symlink_to(self.old/owned)
        external = self.old.parent/'other'
        external.mkdir()
        (external/'keep').touch()
        (self.old/'native-sessions/fixture/other').symlink_to(external)
        claim_user_home(self.old,self.root)
        self.assertTrue((self.root/rel/'fixture').is_file())
        self.assertEqual((self.root/config).read_text(),'fixture')
        self.assertEqual((self.root/'native-sessions/fixture/other').resolve(), external.resolve())
        self.assertTrue((external/'keep').is_file())
        doc=json.loads((self.root/rel/'known_marketplaces.json').read_bytes())
        self.assertEqual(doc,{'path':str(self.root/'github-skill-sources/f'),'url':'https://example.org/'})
        claim_user_home(self.old,self.root)


    def test_never_merge_existing_databases(self):
        self.root.mkdir(mode=0o700)
        for p in [self.old,self.root]:
            (p/'natsum.sqlite').write_text(p.name)
        (self.old/'features').mkdir()
        with self.assertRaises(ValueError):
            claim_user_home(self.old,self.root)
        self.assertTrue((self.old/'features').is_dir())
        for p in [self.old,self.root]:
            self.assertEqual((p/'natsum.sqlite').read_text(),p.name)

    @unittest.skipIf(os.name=='nt','Windows requires junction-specific fixture')
    def test_no_symlinks(self):
        self.root.symlink_to(self.old,target_is_directory=True)
        with self.assertRaises(ValueError):
            claim_user_home(self.old,self.root)
        self.root.unlink()
        (self.old/'features').symlink_to(self.root.parent,target_is_directory=True)
        with self.assertRaises(ValueError):
            claim_user_home(self.old,self.root)

    def test_unrelated_wal_blocks_migration(self):
        self.root.mkdir(mode=0o700)
        (self.root / 'natsum.sqlite-wal').write_text('separate')
        (self.old / 'natsum.sqlite').write_text('source')
        with self.assertRaises(ValueError):
            claim_user_home(self.old,self.root)
        self.assertFalse((self.root / 'natsum.sqlite').exists())

    def test_interrupt_after_db_before_wal(self):
        from unittest.mock import patch
        for suffix in ('', '-shm', '-wal'):
            (self.old / ('natsum.sqlite'+suffix)).write_text('db'+suffix)
        rename=Path.rename
        def fail_wal(path,target):
            if path.name.endswith('-wal'):raise OSError('interrupted')
            return rename(path,target)
        with patch.object(Path,'rename',fail_wal),self.assertRaises(OSError):
            claim_user_home(self.old,self.root)
        self.assertTrue((self.root / 'natsum.sqlite').exists())
        self.assertTrue((self.old / 'natsum.sqlite-wal').exists())
        claim_user_home(self.old,self.root)
        self.assertEqual((self.root / 'natsum.sqlite-wal').read_text(),'db-wal')
        self.assertFalse((self.root / '.desktop-move.json').exists())

    def test_recover_partial_move(self):
        from unittest.mock import patch
        for name in ['native-sessions','kernel-homes','features']:
            (self.old/name).mkdir()
        moved=[]
        normal=Path.rename
        def fail_next(path,target):
            if moved:raise OSError('interrupted')
            moved.append(path.name)
            return normal(path,target)
        with patch.object(Path,'rename',fail_next), self.assertRaises(OSError):
            claim_user_home(self.old,self.root)
        self.assertTrue(moved)
        claim_user_home(self.old,self.root)
        for name in ['native-sessions','kernel-homes','features']:
            self.assertTrue((self.root/name).is_dir())


if __name__=='__main__':
    unittest.main()
