"""Original Agent business ports reuse the existing repositories and dispatch."""
import time
import unittest
from history import History
import test_native_services as fixture

class AgentBusiness(unittest.TestCase):
    setUp=fixture.NativeServicesTests.setUp
    call=fixture.NativeServicesTests.call

    def test_automation_aliases_keep_original_crud_manual_dispatch_and_runs(self):
        row=self.call('agent','createAutomation',{'workspacePath':str(self.work),'title':'Owned Agent automation',
            'prompt':'Return the neutral Agent automation result.','recurring':False,'relativeDelayMinutes':60,
            'modelSelection':{'providerId':'oMLX','modelId':'fixture-model'}})
        aid=row['automationId'];scope={'workspacePath':str(self.work),'automationId':aid}
        self.assertEqual(self.call('agent','listAutomations',{'workspacePath':str(self.work)})[0]['automationId'],aid)
        self.assertEqual(self.call('agent','listAllAutomations')[0]['automationId'],aid)
        self.assertEqual(self.call('agent','updateAutomation',{**scope,'title':'Updated Agent automation'})['title'],'Updated Agent automation')
        self.assertIsNone(self.call('agent','setAutomationEnabled',{**scope,'enabled':False}))
        self.assertFalse(self.call('agent','listAutomations',{'workspacePath':str(self.work)})[0]['enabled'])
        self.call('agent','restartAutomation',scope)
        self.assertEqual(self.model.calls,[])
        self.assertEqual(self.call('agent','runAutomationNow',scope),{'status':'queued'})
        deadline=time.monotonic()+10;runs=[]
        while time.monotonic()<deadline:
            runs=self.call('agent','listAutomationRuns',scope)
            if runs and runs[0].get('outcome') in ('succeeded','failed'):break
            time.sleep(.03)
        self.assertEqual(runs[0].get('outcome'),'succeeded',runs)
        self.assertEqual(len(self.model.calls),1)
        self.assertIsNone(self.call('agent','deleteAutomationRun',{'workspacePath':str(self.work),'runId':runs[0]['runId']}))
        self.assertEqual(self.call('agent','listAutomationRuns',scope),[])
        self.assertIsNone(self.call('agent','deleteAutomation',scope))
        self.assertEqual(self.call('agent','listAutomations',{'workspacePath':str(self.work)}),[])

    def test_app_usage_host_scope_uses_real_all_workspace_counters(self):
        second=self.work.parent/'usage-second';second.mkdir()
        other=History(self.server.history.filename,str(second),None);self.addCleanup(other.close)
        for index,(store,tokens) in enumerate(((self.server.history,10),(other,20))):
            store.call({'op':'append','sessionId':'usage-'+str(index),'expectedTurnCount':0,'turn':{
                'id':'usage-turn-'+str(index),'text':'Neutral stored fixture','answer':'Neutral stored response','reasoning':'',
                'model':'fixture-model','provider':'oMLX','executor':'pi','started':1000,'ended':2000,
                'state':'completedSuccess','usage':{'prompt_tokens':tokens,'completion_tokens':2,'total_tokens':tokens+2}}})
        scoped=self.server.history.call({'op':'appUsage','range':'all','timeZone':'UTC'})
        host=self.call('agent','getAppUsageStats',{'range':'all','timeZone':'UTC'})
        self.assertEqual(scoped['summary']['inputTokens'],10)
        self.assertEqual(host['summary']['inputTokens'],30)
        self.assertEqual(host['summary']['outputTokens'],4)
        self.assertEqual(self.model.calls,[])

    def test_storage_aliases_measure_release_and_require_original_removed_project_policy(self):
        sid='storage-port-owned'
        self.call('session','createSession',{'workspacePath':str(self.work),'sessionId':sid,
            'model':{'providerId':'oMLX','modelId':'fixture-model'}})
        self.server.history.call({'op':'append','sessionId':sid,'expectedTurnCount':0,'turn':{
            'id':'owned-storage-fixture','text':'Synthetic storage fixture','answer':'Synthetic stored answer','reasoning':'',
            'model':'fixture-model','provider':'oMLX','executor':'pi','started':1000,'ended':2000,'state':'completedSuccess'}})
        self.assertIsNotNone(self.call('tasks','getTaskMeta',{'workspacePath':str(self.work),'taskId':sid}))
        profile=self.server.native_services.descriptor_root/sid
        marker=self.work/'workspace-file.txt';marker.write_text('Keep original project files')
        params={'sessionIds':[sid],'directories':[],'workspace':{'workspacePath':str(self.work)}}
        measured=self.call('agent','measureSessionData',{'sessionIds':[sid],'directories':[]})
        self.assertGreater(measured['sessions'][0]['bytes'],0)
        denied=self.call('agent','purgeSessionData',params,status=403)
        self.assertEqual(denied['error']['code'],'project_data_requires_removed')
        released=self.call('agent','releaseSessionsUnderDirectory',{'directory':str(self.work)})
        self.assertIn(sid,released['released']);self.assertEqual(released['busy'],[])
        self.assertTrue(profile.exists())
        tree=self.call('project','readTree',{'includeDeleted':True,'includeTasks':False})
        project=next(row for row in tree['projects'] if any(root['rootPath']==str(self.work) for root in row['roots']))
        self.call('project','deleteProject',project['id'])
        result=self.call('agent','purgeSessionData',params)
        self.assertEqual(result['failed'],[],result);self.assertEqual(result['kept'],[],result)
        self.assertEqual([row['sessionId'] for row in result['deleted']],[sid])
        self.assertFalse(profile.exists());self.assertTrue(marker.exists())
        self.assertEqual(self.model.calls,[])

if __name__=='__main__':unittest.main()
