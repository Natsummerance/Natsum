"""Only synthetic workers/activity; real original file helpers have Node fixtures."""
import threading
from types import SimpleNamespace
import unittest
from native_platform import NativePlatform
from omlx import ModelError

class NativePlatformTests(unittest.TestCase):
    def setUp(self):
        self.calls=[]
        worker=SimpleNamespace(call=lambda params:self.calls.append(params) or {'from':'original-worker'})
        self.server=SimpleNamespace(workspace=SimpleNamespace(root='fixture-workspace'),runs=None,workspace_contexts=None,omlx=None,
            local_features_lock=threading.RLock(),local_features=worker)
        self.platform=NativePlatform(self.server)
    def test_original_signature_forwarded_without_summary_or_copy(self):
        payload={'runId':'Report/中文','artifactId':'a/b','version':1,'fileName':'x','dataBase64':'AQI='}
        result=self.platform.call({'method':'materializeWorkflowArtifactFile','args':[payload]})
        self.assertEqual(result,{'from':'original-worker'})
        self.assertEqual(self.calls,[{'service':'platform','method':'materializeWorkflowArtifactFile','args':[payload]}])
    def test_probe_method_is_forwarded_to_original_not_static_empty(self):
        self.platform.call({'method':'listDockerContainers','args':[]})
        self.assertEqual(self.calls[0]['method'],'listDockerContainers')
    def test_activity_counts_sessions_background_and_legacy_without_text(self):
        self.server.runs=SimpleNamespace(lock=threading.RLock(),rows={'1':{'done':False,'sessionId':'a'},'2':{'done':True,'background_active':True,'sessionId':'a'},'3':{'done':True,'sessionId':'b'}})
        child=SimpleNamespace(workspace=SimpleNamespace(root='other-workspace'),runs=SimpleNamespace(lock=threading.RLock(),rows={'4':{'done':False,'sessionId':'a'}}))
        self.server.workspace_contexts=SimpleNamespace(lock=threading.RLock(),contexts={'other':child})
        self.server.omlx=SimpleNamespace(lock=threading.RLock(),active={'1':SimpleNamespace(),'legacy':SimpleNamespace(runtime_context={'sessionId':'legacy-session'})})
        self.assertEqual(self.platform.call({'method':'getDesktopSessionActivity','args':[]}),{'runningAgentSessionCount':3})
        self.assertEqual(self.calls,[])
    def test_pending_transitions_prevent_desktop_release(self):
        idle=SimpleNamespace(lock=threading.RLock(),rows={'one':dict(status='queued'),
              'two':dict(status='running',sessionId='live'),'three':dict(status='paused')})
        runs=self.server.runs=SimpleNamespace(lock=threading.RLock(),rows={'run':dict(done=False,sessionId='live')},
              workflows={'card':SimpleNamespace(sid='file-only')},_dispatching={'handoff':{}},_editing={'edit':{}},
              paused={'paused':'manual'},queue=[dict(sessionId='locked',editLock={'id':'editor'}),
                   dict(sessionId='locked'),dict(sessionId='ready'),dict(sessionId='paused')],idle=idle)
        get=lambda:self.platform.call({'method':'getDesktopSessionActivity'})['runningAgentSessionCount']
        self.assertEqual(get(),6)
        runs.rows.clear();runs.workflows.clear();runs._dispatching.clear();runs._editing.clear()
        runs.paused['ready']='manual';idle.rows['one']['status']='cancelled';idle.rows['two']['status']='completed'
        self.assertEqual(get(),0)

    def test_unknown_methods_and_malformed_payload_rejected(self):
        for request in [{'method':'runShell','args':[{}]},{'method':'getDesktopSessionActivity','args':[],'unexpected':True},{'method':'listDockerContainers','args':{}},{'method':'getDesktopSessionActivity','args':[1]}]:
            with self.assertRaises(ModelError):self.platform.call(request)

if __name__=='__main__':unittest.main()
