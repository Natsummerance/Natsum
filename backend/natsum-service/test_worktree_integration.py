"""Original service HTTP integration on one isolated host; no native models."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
from urllib.parse import quote
import unittest

from history import History
from service import Server, Workspace


class WorktreeHostIntegrationTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(prefix='natsum-host-gate-');self.addCleanup(temp.cleanup)
        self.root=Path(temp.name).resolve();workspace=self.root/'workspace';workspace.mkdir()
        self.server=Server(0,Workspace(str(workspace)),'http://127.0.0.1:5199')
        self.server.origin='http://'+self.server.expected_host
        self.server.data_root=str(self.root/'state')
        self.server.history=History(str(self.root/'state/history.sqlite'),str(workspace),None)
        self.addCleanup(self.server.history.close)
        thread=threading.Thread(target=self.server.serve_forever,daemon=True);thread.start()
        def close():
            self.server.shutdown();self.server.server_close();self.server.workspace.close();thread.join(timeout=2)
        self.addCleanup(close)
    def request(self,path,body,workspace=None,capability=None):
        headers={'Origin':self.server.origin,'Content-Type':'application/json','X-Natsum-Intent':'1'}
        if workspace:headers['X-Natsum-Workspace']=quote(str(workspace),safe='')
        if capability:headers['X-Natsum-Local-Capability']=capability
        connection=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=20)
        try:
            connection.request('POST','/natsum-files/v1/natsum/'+path,json.dumps(body),headers)
            response=connection.getresponse();return response.status,json.loads(response.read())
        finally:connection.close()
    def call(self,service,method,*args,workspace=None):
        status,body=self.request('gloom',{'service':service,'method':method,'args':list(args)},workspace)
        self.assertEqual(status,200,body);return body['value']
    def test_global_terminal_guard_and_private_project_data_round_trip(self):
        second=self.root/'second';second.mkdir()
        project=self.call('project','saveProject',{'roots':[str(second)]})
        # These always reach the one host terminal instance, despite a workspace
        # header. Ordinary file service paths remain scoped to that workspace.
        self.assertEqual(self.call('terminal','listTerminalIdsUnderPath',{'path':str(second)},workspace=second),[])
        host_worker=self.server.local_features
        self.assertIsNotNone(host_worker)
        # 宿主 worker 的 agent 事件订阅按工作区作用域发起，可能建立（空的）上下文注册表；
        # 全局服务即使携带工作区头也不得为其他工作区建立上下文。
        contexts=self.server.workspace_contexts
        if contexts is not None:self.assertEqual(contexts.contexts,{})
        terminal=self.call('terminal','create',{'cols':80,'rows':24},workspace=second)
        self.assertIn(terminal['id'],self.call('terminal','listTerminalIdsUnderPath',{'path':str(second)}))
        self.assertNotIn(terminal['id'],self.call('terminal','listTerminalIdsUnderPath',{'path':self.server.workspace.root}))
        self.call('terminal','dispose',{'id':terminal['id']})
        # terminal create 按设计为解析 cwd 建立 second 的常驻上下文；它不改变
        # 「终端归属宿主实例」这一事实（上面的 list/dispose 断言已覆盖）。
        status,error=self.request('nativeStorage',{'method':'purgeSessionData','params':{'sessionIds':[],'directories':[],'workspace':{'workspacePath':str(second)}}})
        self.assertEqual(status,403);self.assertEqual(error['error']['code'],'internal_capability_required')
        memory=second/'.natsum/memories/projects'
        import hashlib
        memory=memory/hashlib.sha256(str(second).encode()).hexdigest()[:12]/'memory';memory.mkdir(parents=True);(memory/'MEMORY.md').write_text('fixture only')
        measured=self.call('project','measureProjectData',[project['id']]);self.assertEqual(measured['projects'][0]['memoryBytes'],12)
        status,error=self.request('gloom',{'service':'project','method':'deleteProjectData','args':[project['id']]})
        self.assertEqual(status,400);self.assertIn('requires-removed',error['error']['message'])
        self.call('project','deleteProject',project['id'])
        result=self.call('project','deleteProjectData',project['id']);self.assertEqual(result['freedBytes'],12)
        self.assertFalse(memory.exists());self.assertTrue(second.exists())
        token=host_worker.worktree_call('begin',{'sessionId':'fixture','workspacePath':str(second),'cwd':str(second)})
        self.assertIsInstance(token,str);host_worker.worktree_call('end',{'token':token})
    def test_original_optional_setting_clear_is_atomic_and_revision_checked(self):
        status,body=self.request('settings',{});self.assertEqual(status,200)
        revision=body['value']['revision']
        status,body=self.request('settings',{'expectedRevision':revision,'patch':{'gloom.providerFamilyDomain':'gloom'}})
        self.assertEqual(status,200,body);revision=body['value']['revision']
        status,body=self.request('settings',{'expectedRevision':revision,'patch':{},'clearFields':['gloom.providerFamilyDomain']})
        self.assertEqual(status,200,body)
        self.assertNotIn('gloom.providerFamilyDomain',self.server.history.call({'op':'preferences'})['values'])
        status,error=self.request('settings',{'expectedRevision':body['value']['revision'],'patch':{},'clearFields':['gloom.natsumUnknownField']})
        self.assertEqual(status,400,error)
        status,error=self.request('settings',{'expectedRevision':revision,'patch':{},'clearFields':['gloom.providerFamilyDomain']})
        self.assertEqual(status,409,error);self.assertEqual(error['error']['code'],'REVISION_CONFLICT')

if __name__=='__main__':unittest.main()
