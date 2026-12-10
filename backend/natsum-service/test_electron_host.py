"""Capability-only original Host ports on isolated project/HTTP owners."""
import json
from types import MethodType, SimpleNamespace

from test_worktree_integration import WorktreeHostIntegrationTests


class ElectronHostTests(WorktreeHostIntegrationTests):
    def test_private_repository_ports_match_original_allowlist_and_same_owner(self):
        from host_operations import ELECTRON_REPOSITORY_METHODS
        root=__import__('pathlib').Path(__file__).resolve().parents[2]
        import subprocess
        source="import {electronHostRepositoryMethods as m} from './backend/natsum-electron/private-repository-ports.mjs';process.stdout.write(JSON.stringify(Object.entries(m).flatMap(([k,v])=>v.map(x=>k+'.'+x))));"
        methods=json.loads(subprocess.check_output(['node','--input-type=module','-e',source],cwd=root,text=True))
        self.assertEqual(set(methods),set(ELECTRON_REPOSITORY_METHODS))
        query={'method':'automationRepository.getRun','args':['synthetic-missing-run']}
        code,error=self.request('electronHost',query);self.assertEqual(code,403)
        code,value=self.request('electronHost',query,capability=self.server.internal_capability)
        self.assertEqual(code,200,value);self.assertIsNone(value['value'])
        code,value=self.request('electronHost',{'method':'offPeakRepository.get','args':['synthetic-missing-ticket']},capability=self.server.internal_capability)
        self.assertEqual(code,200,value);self.assertIsNone(value['value'])
        code,value=self.request('electronHost',{'method':'automationRepository.close','args':[]},capability=self.server.internal_capability)
        self.assertEqual(code,400)

    def test_private_model_view_uses_current_machine_account_without_exporting_credentials(self):
        tokens={1:'a'*43,2:'b'*43}
        self.server.deeksuck=SimpleNamespace(_get=lambda token:next(({'user':{'id':uid},'origin':'https://fixture.invalid'} for uid,value in tokens.items() if value==token),None))
        seen=[]
        def scoped(_account,token):
            seen.append(token)
            uid=next((uid for uid,value in tokens.items() if value==token),None)
            return SimpleNamespace(models=lambda:[{'provider':'DeekSuck','id':'owner-'+str(uid),'name':'Owned fixture model','efforts':['high'],'defaultEffort':'high','loaded':True}])
        self.server.omlx=SimpleNamespace(for_account=scoped)
        for uid,token in tokens.items():
            self.server.account_token=token
            code,body=self.request('electronHost',{'method':'modelSelection.getView','args':[]},capability=self.server.internal_capability)
            self.assertEqual(code,200,body)
            self.assertEqual(body['value']['providers'][0]['models'][0]['modelId'],'owner-'+str(uid))
            serialized=json.dumps(body)
            for credential in tokens.values():self.assertNotIn(credential,serialized)
            self.assertNotIn('apiKey',serialized);self.assertNotIn('cookie',serialized)
        self.assertIn(tokens[1],seen);self.assertIn(tokens[2],seen)

    def test_private_project_ports_use_same_repository_and_are_not_public_services(self):
        description=self.call('runtime','describe')
        self.assertNotIn('electronHost',description)
        code,error=self.request('electronHost',{'method':'project.findCreationReceipts','args':[{'clientId':'fixture','commandId':'fixture'}]})
        self.assertEqual(code,403);self.assertEqual(error['error']['code'],'internal_capability_required')
        code,body=self.request('electronHost',{'method':'project.findCreationReceipts','args':[{'clientId':'fixture','commandId':'fixture'}]},capability=self.server.internal_capability)
        self.assertEqual(code,200,body);self.assertEqual(body['value'],[])
        project=self.call('project','saveProject',{'roots':[self.server.workspace.root]})
        code,body=self.request('electronHost',{'method':'project.reserveFork','args':[{'workspacePath':self.server.workspace.root,'taskId':'fixture-child','projectId':project['id']}]},capability=self.server.internal_capability)
        self.assertEqual(code,200,body)
        directories=self.call('project','resolveSessionDirectories',{'workspacePath':self.server.workspace.root,'taskId':'fixture-child'})
        self.assertEqual(directories['workspacePath'],self.server.workspace.root)
        code,error=self.request('gloom',{'service':'electronHost','method':'project.reserveFork','args':[{}]})
        self.assertNotEqual(code,200,error)

    def test_sensitive_plugin_query_is_capability_only_and_not_advertised(self):
        description=self.call('runtime','describe')
        self.assertNotIn('readPluginUserOptions',description.get('agent',[]))
        # Deliberately synthetic owner result: no native process, user settings,
        # actual credential store or model is touched by this HTTP boundary test.
        def query(_owner,params,*,bridge=None):
            self.assertEqual(params,{'method':'plugins/readUserOptions','params':{'pluginId':'fixture-plugin'}})
            return {'values':{'fixtureOption':'owned-fixture-value'}}
        from native_services import NativeServices
        if self.server.native_services is None:self.server.native_services=NativeServices(self.server)
        self.server.native_services.host_plugin_query=MethodType(query,self.server.native_services)
        request={'method':'plugins.readUserOptions','args':[{'pluginId':'fixture-plugin'}]}
        code,error=self.request('electronHost',request);self.assertEqual(code,403)
        code,body=self.request('electronHost',request,capability=self.server.internal_capability)
        self.assertEqual(code,200,body);self.assertEqual(body['value']['values']['fixtureOption'],'owned-fixture-value')
        code,error=self.request('gloom',{'service':'agent','method':'host_plugin_query','args':[request]})
        self.assertNotEqual(code,200,error)
