"""Real private folders, profile links and move failures. No installed product."""
from pathlib import Path
from unittest.mock import patch
import os
import json
import sys
import tempfile
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'packaging'))
import windows_locations as loc


class LocationTest(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base=Path(temp.name).resolve()
        control=self.base/'pointer'
        self.app=self.base/'Natsum/App'
        self.app.mkdir(parents=True)
        (self.app/'.natsum-install').write_text(loc.PRODUCT+'\n0.2.20\n',newline='\n')
        (self.app/'Natsum.exe').write_bytes(b'program')
        (self.app/'Uninstall.exe').write_bytes(b'uninstaller')
        self.dest=self.base/'移动 目录'
        self.dest.mkdir()
        ctx=patch.multiple(loc, CONTROL=control, CURRENT=control/'locations.json', APP=self.app,
                           LOCAL=self.base/'local', CLEANUP=control/'previous.json',
                           PENDING=control/'pending.json',registry=lambda a,b:None)
        ctx.start()
        self.addCleanup(ctx.stop)
        home=patch.object(Path,'home',return_value=self.base/'user')
        home.start()
        self.addCleanup(home.stop)
        self.paths=loc.layout(self.app,install=True)
        self.assertEqual(self.paths['data'], self.app.parent/'.natsum')
        data=self.paths['data']
        (data/'kernel-homes/zcode/plugins').mkdir(parents=True)
        (data/'kernel-homes/zcode/plugins/sample').write_bytes(b'plugin')
        loc.attach_plugins(self.paths)
        self.rel='native-sessions/w/s/zcode/native-state/a/storage/cli/plugins'
        (data/self.rel).parent.mkdir(parents=True)
        loc.junction(data/'kernel-homes/zcode/plugins',data/self.rel)
        (data/'natsum.sqlite').write_bytes(b'fixture')
        os.link(data/'natsum.sqlite', data/'hard-link')
        (self.paths['runtime']/'desktop.json').write_bytes(b'{}')
        (self.paths['plugins']/'e5').write_bytes(b'e5')
        for metadata in ('known_marketplaces.json','installed_plugins.json'):
            (self.paths['plugins']/'zcode'/metadata).write_text(json.dumps(self.plugin_record(self.paths)))

    def plugin_record(self, paths):
        return {'sources':[str(paths['plugins']/'zcode/sample'),str(paths['data']/'github-skill-sources'),
                            str(paths['data']/'kernel-homes/zcode/plugins/sample'),'https://example.org/skills',
                            str(self.base/'another/public')]}


    def verify(self,paths):
        self.assertEqual((paths['application']/'Natsum.exe').read_bytes(),b'program')
        self.assertEqual((paths['data']/'natsum.sqlite').read_bytes(),b'fixture')
        self.assertTrue((paths['data']/'hard-link').samefile(paths['data']/'natsum.sqlite'))
        self.assertEqual((paths['data']/self.rel/'sample').read_bytes(),b'plugin')
        self.assertTrue((paths['data']/self.rel).samefile(paths['plugins']/'zcode'))
        self.assertEqual((paths['runtime']/'desktop.json').read_bytes(),b'{}')
        self.assertEqual((paths['plugins']/'e5').read_bytes(),b'e5')
        loc.attach_plugins(paths)
        for metadata in ('known_marketplaces.json','installed_plugins.json'):
            self.assertEqual(loc.read(paths['plugins']/'zcode'/metadata),self.plugin_record(paths))

    def move(self,what):
        after=loc.plan(self.paths,{what:str(self.dest)})
        loc.transfer(self.paths,after)
        self.assertEqual(loc.layout(after['application']), after)
        self.verify(after)
        receipt=loc.read(loc.CLEANUP)
        loc.retire(self.paths,after,receipt['completed'])
        self.verify(after)
        self.assertFalse(self.paths[what].exists())
        return after

    def test_application(self):
        new=self.move('application')
        self.assertEqual(new['runtime'],self.dest/'Natsum/Runtime')
        self.assertEqual(new['plugins'],self.dest/'Natsum/Plugins')
        self.assertEqual(new['data'],self.dest/'Natsum/.natsum')

    def test_plugins(self):
        new=self.move('plugins')
        self.assertEqual(new['data'], self.paths['data'])

    def test_data(self):
        new=self.move('data')
        self.assertEqual(new['plugins'], self.paths['plugins'])

    def test_failure_before_switch(self):
        error=OSError('interrupted')
        new=loc.plan(self.paths,{'application':str(self.dest)})
        original=loc.copy_file
        def copy(path,other):
            if path.name in ('hard-link','natsum.sqlite'):
                raise error
            return original(path,other)
        with patch.object(loc,'copy_file',side_effect=copy), self.assertRaises(OSError):
            loc.transfer(self.paths,new)
        self.assertEqual(loc.layout(self.app),self.paths)
        self.verify(self.paths)
        self.assertFalse(any(p.exists() for p in new.values()))

    def test_new_file_after_switch_is_never_removed(self):
        new=loc.plan(self.paths,{'data':str(self.dest)})
        loc.transfer(self.paths,new)
        leftover=self.paths['data']/'keep'
        leftover.write_bytes(b'user')
        with self.assertRaises(ValueError):
            loc.retire(self.paths,new,loc.read(loc.CLEANUP)['completed'])
        self.assertEqual(leftover.read_bytes(),b'user')
        self.verify(new)

    def test_fails_closed(self):
        for parent in (self.paths['plugins'],self.paths['runtime'],self.paths['application']):
            with self.assertRaises(ValueError):
                loc.plan(self.paths,{'data':str(parent)})
        new=loc.plan(self.paths,{'plugins':str(self.dest)})
        loc.junction(self.dest,self.paths['plugins']/'unexpected')
        with self.assertRaises(ValueError):
            loc.transfer(self.paths,new)
        self.verify(self.paths)
        (self.dest/'.natsum').mkdir()
        with self.assertRaises(ValueError):
            loc.plan(self.paths,{'data':str(self.dest)})

    def test_installer_will_not_remove_an_extra_file_or_follow_a_link(self):
        resources=self.app/'resources'
        resources.mkdir()
        loc.save(resources/'distribution.json',{'files':['resources','.natsum-install','Natsum.exe']})
        loc.check_install(self.app,self.app)
        extra=self.app/'my project.txt'
        extra.write_text('keep')
        with self.assertRaises(ValueError):
            loc.check_install(self.app,self.app)
        self.assertEqual(extra.read_text(),'keep')
        extra.unlink()
        loc.junction(self.dest,resources/'external')
        with self.assertRaises(ValueError):
            loc.check_install(self.app,self.app)

    def test_user_selected_independent_roots_and_restart(self):
        choices={k:str(self.dest/k) for k in ('plugins','application','data')}
        for folder in choices.values():Path(folder).mkdir()
        proposed=loc.process('preview',choices)['next']
        self.assertEqual(loc.process('queue',choices)['next'],proposed)
        self.assertEqual(loc.process('get',{})['current'],loc.text_paths(self.paths))
        switched=loc.process('apply',{})
        self.assertTrue(switched['moved'])
        self.assertEqual(switched['current'],proposed)
        new=loc.checked(proposed)
        self.verify(new)
        with patch.object(loc,'APP',new['application']):
            self.assertEqual(loc.process('finish',{})['current'],proposed)
            self.assertFalse(loc.CLEANUP.exists())
        self.verify(new)
        self.assertFalse(self.app.exists())
