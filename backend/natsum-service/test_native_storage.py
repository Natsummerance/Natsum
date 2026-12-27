"""Isolated storage/actor fixtures; never opens a user's native profile."""
import hashlib
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

from history import History
from native_storage import NativeStorage
from omlx import ModelError
from runs import Runs
from native_task_storage import NativeTaskStorage
from zcode_home import prepare_zcode_home


class NativeStorageTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='natsum-storage-');self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve();self.workspace=self.root/'workspace';self.workspace.mkdir()
        self.data=self.root/'state'
        history=History(str(self.data/'history.sqlite'),str(self.workspace),None);self.addCleanup(history.close)
        self.server=SimpleNamespace(workspace=SimpleNamespace(root=str(self.workspace)),data_root=str(self.data),history=history,
            native_services=SimpleNamespace(lock=threading.RLock(),sessions={}),runs=None,native_actors=None,workspace_contexts=None)
        self.storage=NativeStorage(self.server)
    def append(self,sid='session'):
        self.server.history.call({'op':'append','sessionId':sid,'expectedTurnCount':0,'turn':{
            'id':'turn-'+sid,'text':'Owned fixture','answer':'Fixture result','reasoning':'','model':'fixture','started':1000,'ended':2000,'state':'completedSuccess'}})
        path=self.storage._profile(str(self.workspace),sid);path.mkdir(parents=True);(path/'session.json').write_text('fixture',encoding='utf8')
        return path
    def params(self,sids):return {'sessionIds':sids,'directories':[],'workspace':{'workspacePath':str(self.workspace)}}
    def actor(self,sid='session',busy=False):
        ready=threading.Event();dead=threading.Event()
        if not busy:ready.set()
        closed=[]
        actor=SimpleNamespace(lock=threading.RLock(),ready=ready,dead=dead,actor_background=None,requests={},control_requests={},
            resources=SimpleNamespace(server=SimpleNamespace(model_active=0),context={'workspace':str(self.workspace)}),
            close=lambda:closed.append(True))
        key=(str(self.workspace),sid,'fixture','signature')
        self.server.native_actors=SimpleNamespace(lock=threading.RLock(),actors={key:actor})
        return actor,closed
    def test_measure_purge_reuses_history_tombstone_and_only_owned_profile(self):
        path=self.append();external=self.workspace/'work.txt';external.write_text('kept')
        measured=self.storage.measure_session_data({'sessionIds':['session'],'directories':[]})
        self.assertEqual(measured,{'sessions':[{'sessionId':'session','bytes':7}],'memory':[]})
        result=self.storage.purge_session_data(self.params(['session']))
        self.assertEqual(result,{'deleted':[{'sessionId':'session','bytes':7}],'kept':[],'failed':[],'memory':[]})
        self.assertFalse(path.exists());self.assertTrue(external.exists())
        self.assertEqual(self.server.history.call({'op':'list'})['sessions'],[])
        with self.assertRaises(ModelError):self.server.history.call({'op':'append','sessionId':'session','expectedTurnCount':0,'turn':{'id':'late','text':'fixture','answer':'fixture','model':'fixture','started':3000}})
    def test_busy_actor_and_cross_session_reference_keep_all_data(self):
        path=self.append();actor,closed=self.actor(busy=True)
        result=self.storage.purge_session_data(self.params(['session']))
        self.assertEqual(result['kept'],[{'sessionId':'session','reason':'running'}]);self.assertTrue(path.exists());self.assertEqual(closed,[])
        actor.ready.set();self.server.native_services.sessions['fork']={'parentSessionId':'session'}
        result=self.storage.purge_session_data(self.params(['session']))
        self.assertEqual(result['kept'],[{'sessionId':'session','reason':'referenced'}]);self.assertEqual(closed,[])
    def test_release_is_existing_only_and_does_not_stop_busy_actor(self):
        actor,closed=self.actor(busy=True)
        self.assertEqual(self.storage.release_sessions_under_directory({'directory':str(self.workspace)}),{'released':[],'busy':['session']})
        actor.ready.set();self.assertEqual(self.storage.release_sessions_under_directory({'directory':str(self.workspace)}),{'released':['session'],'busy':[]})
        self.assertEqual(closed,[True]);self.assertEqual(self.server.native_actors.actors,{})
        self.assertFalse(self.data.joinpath('native-sessions').exists())
    def test_memory_uses_original_hash_and_symlink_escape_is_rejected(self):
        memory=self.storage._memory(str(self.workspace));memory.mkdir(parents=True);(memory/'MEMORY.md').write_bytes(b'fixture memory')
        self.assertEqual(self.storage.measure_session_data({'sessionIds':[],'directories':[{'workspacePath':str(self.workspace)}]})['memory'][0]['bytes'],14)
        self.storage.purge_session_data(self.params([])|{'directories':[{'workspacePath':str(self.workspace)}]})
        self.assertFalse(memory.exists());self.assertTrue(self.workspace.exists())
        self.append();profile=self.storage._profile(str(self.workspace),'session');profile.rename(profile.with_name('saved'))
        external=self.root/'external';external.mkdir();(external/'keep.txt').write_text('kept');profile.symlink_to(external,target_is_directory=True)
        result=self.storage.purge_session_data(self.params(['session']))
        self.assertEqual(result['failed'][0]['code'],'storage_symlink');self.assertTrue((external/'keep.txt').exists())
    def test_persisted_active_run_is_checked_before_deleting_any_files(self):
        path=self.append();runs=Runs(self.server,self.server.history.filename);self.addCleanup(runs.close)
        turn={'id':'owned-running','text':'Fixture','answer':'','reasoning':'','model':'fixture','started':3000,'state':'running'}
        runs._call('open',workspace=str(self.workspace),guiSessionId='session',executor='pi',requestId='owned-running',turn=turn,model={'id':'fixture','provider':'fixture'})
        result=self.storage.purge_session_data(self.params(['session']))
        self.assertEqual(result['failed'][0]['code'],'RUN_CONFLICT');self.assertTrue((path/'session.json').exists())
        self.assertEqual(self.server.history.call({'op':'load','sessionId':'session'})['turns'][0]['id'],'turn-session')
    def test_changed_history_revision_keeps_profile_and_new_turn(self):
        path=self.append();old=self.storage._known()
        self.server.history.call({'op':'append','sessionId':'session','expectedTurnCount':1,'turn':{
            'id':'second','text':'Owned second','answer':'Kept','reasoning':'','model':'fixture','started':3000,'ended':4000,'state':'completedSuccess'}})
        self.storage._known=lambda:old
        result=self.storage.purge_session_data(self.params(['session']))
        self.assertEqual(result['failed'][0]['code'],'REVISION_CONFLICT');self.assertTrue(path.exists())
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':'session'})['turns']),2)
    def test_persistent_owner_reference_survives_restart_and_batch_purge_includes_cold_draft(self):
        path=self.append();child=self.storage._profile(str(self.workspace),'child');child.mkdir(parents=True)
        (child/'owner.json').write_text(json.dumps({'workspacePath':str(self.workspace),'cwd':str(self.workspace),'parentSessionId':'session','createdAt':2000}))
        result=self.storage.purge_session_data(self.params(['session']))
        self.assertEqual(result['kept'],[{'sessionId':'session','reason':'referenced'}]);self.assertTrue(path.exists())
        result=self.storage.purge_session_data(self.params(['session','child']))
        self.assertEqual({row['sessionId'] for row in result['deleted']},{'session','child'});self.assertFalse(child.exists())
    def test_private_zcode_profile_preserves_unrelated_plugins_and_is_idempotent(self):
        from zcode_home import SITE_PLUGIN, plugin_catalog
        state=self.data/'native-controls/zcode'
        config=self.data/'kernel-homes/zcode/.zcode/cli/config.json'
        config.parent.mkdir(parents=True)
        settings={'features':{'mcp':True},'preferences':{'mode':'unchanged'},
                  'plugins':{'suppressedBuiltins':['other@official'],
                             'enabledPlugins':{'zcode-site@local':True,SITE_PLUGIN:True}}}
        config.write_text(json.dumps(settings))
        prepare_zcode_home(self.data,state)
        settings['plugins']['enabledPlugins'][SITE_PLUGIN]=False
        settings['plugins']['suppressedBuiltins'].append(SITE_PLUGIN)
        self.assertEqual(json.loads(config.read_text()),settings)
        before=config.stat()
        prepare_zcode_home(self.data,state)
        self.assertEqual(config.stat().st_ino,before.st_ino)
        self.assertEqual(config.stat().st_mtime_ns,before.st_mtime_ns)
        other={'name':'zcode-site','marketplace':'local'}
        source={'plugins':[other,{'id':SITE_PLUGIN}],'diagnostics':['untouched']}
        self.assertEqual(plugin_catalog(source),{'plugins':[other],'diagnostics':['untouched']})
        self.assertEqual(len(source['plugins']),2)
        config.write_text('not valid json')
        with self.assertRaises(ModelError):
            prepare_zcode_home(self.data,state)
        self.assertEqual(config.read_text(),'not valid json')

    def test_shared_zcode_plugin_link_is_not_charged_and_task_plan_tracks_its_identity(self):
        path=self.append();native=path/'zcode/native-state/authority'
        home=Path(prepare_zcode_home(self.data,native));shared=home/'plugins';(shared/'keep.txt').write_text('shared plugin')
        link=native/'storage/cli/plugins'
        self.assertEqual(self.storage.measure_session_data({'sessionIds':['session'],'directories':[]})['sessions'][0]['bytes'],7)
        services=SimpleNamespace(server=self.server,_local=lambda *_:{'archived':True},lock=threading.RLock(),sessions={})
        task=NativeTaskStorage(services);params={'sessionId':'session','workspace':{'workspacePath':str(self.workspace)}}
        before=task.preview(params)
        (shared/'keep.txt').write_text('shared plugin changed by another session')
        self.assertEqual(task.preview(params)['revision'],before['revision'])
        import os
        info=link.lstat();os.utime(link,ns=(info.st_atime_ns,info.st_mtime_ns+1_000_000),follow_symlinks=False)
        changed=task.execute({**params,'operationId':'fixture','revision':before['revision']})
        self.assertEqual(changed['reason'],'changed');self.assertTrue(path.exists())
        current=task.preview(params);result=task.execute({**params,'operationId':'fixture-next','revision':current['revision']})
        self.assertEqual(result['status'],'deleted');self.assertFalse(path.exists())
        self.assertEqual((shared/'keep.txt').read_text(),'shared plugin changed by another session')
    def test_unknown_or_changed_plugin_links_are_rejected_before_history_or_files_delete(self):
        path=self.append();native=path/'zcode/native-state/authority'
        home=Path(prepare_zcode_home(self.data,native));link=native/'storage/cli/plugins'
        external=self.root/'external';external.mkdir();(external/'keep.txt').write_text('kept')
        original=self.server.history.exchange
        def change(request):
            if request.get('op')=='purgeOwned':link.unlink();link.symlink_to(external,target_is_directory=True)
            return original(request)
        self.server.history.exchange=change
        result=self.storage.purge_session_data(self.params(['session']))
        self.assertEqual(result['failed'][0]['code'],'storage_symlink');self.assertTrue(path.exists())
        self.assertEqual(len(self.server.history.call({'op':'load','sessionId':'session'})['turns']),1)
        self.assertTrue((external/'keep.txt').exists());self.assertTrue((home/'plugins').is_dir())
        with self.assertRaises(ModelError):self.storage.measure_session_data({'sessionIds':['session'],'directories':[]})

if __name__=='__main__':unittest.main()
