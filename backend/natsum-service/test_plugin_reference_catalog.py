"""agent.getPluginReferenceCatalog routing for the [auto] executor path.

The rebuilt renderer reaches this entry for new drafts and non-ZCode sessions
with executor auto; the adapter must answer from the official ZCode management
producer (plugins/referenceCatalog) instead of raising native_adapter_missing.
Mirrors the subscribeConversationV4 auto-executor routing precedent.
"""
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

    def test_non_zcode_session_uses_workspace_authority_or_native_identity(self):
        with self.native.lock:
            self.native.sessions['plain']={'executor':'dsh'}
            self.native.sessions['frozen']={'executor':'dsh','nativeSessionId':'native-1'}
        # A non-ZCode session has no session-owned freeze: workspace scope.
        self.native.call({'service':'agent','method':'getPluginReferenceCatalog',
            'args':[{'workspacePath':self.server.workspace.root,'sessionId':'plain'}]})
        self.assertNotIn('sessionId',self.calls[-1][1])
        # A session that does hold a native identity keeps its frozen catalog.
        self.native.call({'service':'agent','method':'getPluginReferenceCatalog',
            'args':[{'workspacePath':self.server.workspace.root,'sessionId':'frozen'}]})
        self.assertEqual(self.calls[-1][1].get('sessionId'),'native-1')

    def test_zcode_executor_keeps_the_plugin_management_producer(self):
        seen=[]
        native=self.native
        native._plugin=lambda method,params,bridge,executor:(seen.append((method,executor)),{'authority':'session','plugins':[]})[1]
        result=self.native.call({'service':'agent','method':'getPluginReferenceCatalog','executor':'zcode',
            'args':[{'workspacePath':self.server.workspace.root}]})
        self.assertEqual(result,{'authority':'session','plugins':[]})
        self.assertEqual(seen,[('getPluginReferenceCatalog','zcode')])

    def test_foreign_workspace_still_rejected(self):
        with self.assertRaises(ModelError) as raised:
            self.native.call({'service':'agent','method':'getPluginReferenceCatalog',
                'args':[{'workspacePath':'/somewhere/else'}]})
        self.assertEqual(raised.exception.code,'workspace_mismatch')


if __name__=='__main__':unittest.main()