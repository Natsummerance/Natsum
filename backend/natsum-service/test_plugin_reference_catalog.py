"""Composer references use the session's actual owner or the workspace catalog."""
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace

from history import History
from native_services import NativeServices
from omlx import ModelError


class PluginReferenceCatalogRoutingTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-plugin-catalog-');self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name).resolve();workspace=root/'workspace';workspace.mkdir()
        self.history=History(str(root/'state/history.sqlite'),str(workspace),None);self.addCleanup(self.history.close)
        self.server=SimpleNamespace(workspace=SimpleNamespace(root=str(workspace)),history=self.history,runs=None,
            data_root=str(root/'data'),origin='http://127.0.0.1:1',feature_account=None,local_features_lock=threading.RLock(),
            native_services=None,modes=SimpleNamespace(lock=threading.RLock(),sessions={}),native_actors=None,owner=None)
        self.native=NativeServices(self.server);self.addCleanup(self.native.close)
        self.server.native_services=self.native
        self.server.native_actors=SimpleNamespace(lock=threading.RLock(),actors={})
        self.calls=[]
        calls=self.calls
        native=self.native
        class FakeManagement:
            def request(self,method,params):
                calls.append((method,params))
                return {'authority':'workspace','plugins':[]}
        native._management_actor=lambda:FakeManagement()

    def test_describe_advertises_catalog_for_every_executor(self):
        for executor in ('auto','model','zcode','dsh','pi','claude'):
            self.assertIn('getPluginReferenceCatalog',self.native.describe(executor)['agent'],executor)
        # Exactly one advertisement per executor list; the zcode block must not
        # double-list it now that the method is unconditional.
        for executor in ('auto','zcode','dsh'):
            self.assertEqual(self.native.describe(executor)['agent'].count('getPluginReferenceCatalog'),1,executor)

    def test_call_routes_catalog_for_auto_executor_without_adapter_missing(self):
        result=self.native.call({'service':'agent','method':'getPluginReferenceCatalog',
            'args':[{'workspacePath':self.server.workspace.root}]})
        self.assertEqual(result,{'authority':'workspace','plugins':[]})
        method,body=self.calls[-1]
        self.assertEqual(method,'plugins/referenceCatalog')
        self.assertEqual(body['workspace'],{'workspacePath':self.server.workspace.root,'workspaceKey':self.server.workspace.root})
        self.assertNotIn('sessionId',body)

    def test_non_zcode_and_cold_sessions_never_forward_an_id_to_management(self):
        with self.native.lock:
            self.native.sessions['plain']={'executor':'dsh'}
            self.native.sessions['frozen']={'executor':'dsh','nativeSessionId':'native-1'}
            self.native.sessions['cold']={'executor':'zcode','nativeSessionId':'native-2'}
        for sid in ('plain','frozen','cold','unknown'):
            for executor in ('auto','zcode'):
                self.assertEqual(self.catalog(sid,executor)['authority'],'workspace')
                self.assertNotIn('sessionId',self.calls[-1][1])

    def catalog(self,sid,executor='auto',remote=False):
        return self.native.call({'service':'agent','method':'getPluginReferenceCatalog','executor':executor,
            'trustedClientMode':'web-remote-replayable' if remote else 'desktop-continuous',
            'args':[{'workspacePath':self.server.workspace.root,'sessionId':sid}]})

    def actor(self,sid='chat',native='owned',key='first'):
        def request(protocol,wire):
            self.calls.append((protocol,wire))
            return {'authority':'session','plugins':[{'pluginId':'sample@fixture'},
                {'pluginId':'zcode-site@zcode-plugins-official'}]}
        actor=SimpleNamespace(native_session_id=native,native_snapshots={},lock=threading.RLock(),
            dead=threading.Event(),request=request)
        self.server.native_actors.actors[(self.server.workspace.root,sid,'zcode',key)]=actor
        self.native.sessions[sid]={'executor':'zcode','nativeSessionId':native}
        return actor

    def test_resident_catalog_respects_native_alias_and_pocket_scope(self):
        self.actor()
        for executor in ('auto','pi','zcode'):
            self.assertEqual(self.catalog('chat',executor),{'authority':'session','plugins':[{'pluginId':'sample@fixture'}]})
            self.assertEqual(self.calls[-1][1]['sessionId'],'owned')
        self.assertEqual(self.catalog('chat',remote=True)['authority'],'workspace')
        self.assertNotIn('sessionId',self.calls[-1][1])
        self.assertEqual(self.catalog('owned')['authority'],'workspace')

    def test_stale_resident_and_ambiguous_owners_are_not_guessed(self):
        first=self.actor()
        first.native_session_id='other'
        self.assertEqual(self.catalog('chat')['authority'],'workspace')
        self.actor(key='second')
        with self.assertRaises(ModelError) as caught:self.catalog('chat')
        self.assertEqual(caught.exception.code,'native_identity_ambiguous')
        first.dead.set()
        self.assertEqual(self.catalog('chat')['authority'],'session')

    def test_fork_catalog_uses_only_the_bound_child_and_verified_worktree(self):
        actor=self.actor()
        self.native.sessions['child']={'executor':'zcode','nativeSessionId':'native-child','nativeProfileOwner':'chat',
            'workspacePath':self.server.workspace.root,'nativeWorktree':True,'nativeWorkspacePath':'/fixture/checkout'}
        self.assertEqual(self.catalog('child')['authority'],'workspace')
        actor.native_snapshots['native-child']={}
        self.assertEqual(self.catalog('child')['authority'],'session')
        self.assertEqual(self.calls[-1][1]['sessionId'],'native-child')
        self.assertEqual(self.calls[-1][1]['workspace']['workspacePath'],'/fixture/checkout')

    def test_previous_auto_kernel_cannot_supply_another_kernels_catalog(self):
        self.actor()
        self.server.runs=SimpleNamespace(lock=threading.RLock(),rows={
            'turn':{'sessionId':'chat','turn':{'executor':'pi','started':1},'done':True}})
        self.assertEqual(self.catalog('chat')['authority'],'workspace')
        self.server.runs.rows['turn']['turn']['executor']='zcode'
        self.assertEqual(self.catalog('chat')['authority'],'session')

    def test_foreign_workspace_still_rejected(self):
        with self.assertRaises(ModelError) as raised:
            self.native.call({'service':'agent','method':'getPluginReferenceCatalog',
                'args':[{'workspacePath':'/somewhere/else'}]})
        self.assertEqual(raised.exception.code,'workspace_mismatch')


if __name__=='__main__':unittest.main()
