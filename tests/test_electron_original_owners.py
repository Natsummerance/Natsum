"""Original Electron processes with an isolated native owner; no model inference."""
import json
import os
from pathlib import Path
import subprocess
import shutil
import traceback
import threading
import time
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import test_native_services as native_fixture
ROOT=native_fixture.ROOT


class ElectronOriginalOwnerTests(unittest.TestCase):
    setUp=native_fixture.NativeServicesTests.setUp
    call=native_fixture.NativeServicesTests.call
    def test_original_main_product_bootstrap(self):
        self._product_bootstrap()
    def test_original_main_browser_executor(self):
        self._product_bootstrap(browser=True)
    def test_original_native_browser_roundtrip_to_main(self):
        self._product_bootstrap(browser=True,native_browser=True)
    def test_original_main_app_control_navigation(self):
        self._product_bootstrap(browser=True,app_navigation=True)
    def _product_bootstrap(self,browser=False,native_browser=False,app_navigation=False):
        from service import Workspace
        from deeksuck_auth import AuthError
        if native_browser:
            before=self.server.preferences.call({},self.server.history)
            self.server.preferences.call({'expectedRevision':before['revision'],'patch':{'gloom.toolSearchMode':'auto'}},self.server.history)
        server_errors=[]
        responses=[]
        parent_handler=self.server.RequestHandlerClass
        class DiagnosticHandler(parent_handler):
            def log_request(handler,code='-',size='-'):
                responses.append((handler.path,code))
        self.server.RequestHandlerClass=DiagnosticHandler
        self.server.handle_error=lambda *_:server_errors.append(traceback.format_exc())
        model_rows=self.bridge.models()
        self.bridge.models=lambda:[{**row,'name':'Owned fixture model'} for row in model_rows]
        frontend=Path(self.temp.name)/'frontend'
        shutil.copytree(ROOT/'backend/natsum-electron/dist/renderer',frontend/'assets/electron')
        shutil.copytree(ROOT/'frontend/gloom-app/natsum-web-dist/assets/dumps',frontend/'assets/dumps')
        shutil.copyfile(ROOT/'frontend/gloom-app/natsum-web-dist/favicon.ico',frontend/'favicon.ico')
        (frontend/'assets/browser-probe.html').write_text('<!doctype html><title>Owned Browser fixture</title><body><p>Original browser reverse proof</p></body>')
        self.server.frontend=Workspace(str(frontend));self.addCleanup(self.server.frontend.close)
        def content(_token,params):
            if params=={'op':'info'}:return {'origin':self.server.origin,'appVersion':'0.1.9'}
            raise AuthError(503,'fixture_site_disabled','No external website in isolated Main fixture')
        self.server.deeksuck=SimpleNamespace(_get=lambda _:None,origin=lambda:self.server.origin,
            session=lambda *_:({'authenticated':False},None),client_content=content)
        runtime=ROOT/'runtime/deps/electron/darwin-arm64/Electron.app/Contents/MacOS/Electron'
        with tempfile.TemporaryDirectory(prefix='natsum-electron-owner-') as directory:
            profile=Path(directory).resolve();env=dict(os.environ);env.pop('ELECTRON_RUN_AS_NODE',None)
            env.update(NATSUM_ELECTRON_OWNER_FIXTURE=str(profile),NATSUM_ELECTRON_PRODUCT_PROBE='1',
                NATSUM_ELECTRON_OWNER_CONTEXT=json.dumps({'origin':self.server.origin,'workspace':str(self.work),
                    'profile':str(Path(self.server.data_root)/'features'),'ownerPid':os.getpid(),'capability':self.server.internal_capability}))
            cancelled=threading.Event();browser_thread=None
            if browser:
                from native_browser import browser_owner
                broker=browser_owner(self.server)
                env['NATSUM_ELECTRON_BROWSER_PROBE']='1'
                def exercise():
                    try:
                        end=time.monotonic()+20
                        while time.monotonic()<end and not cancelled.is_set():
                            with broker.lock:online=bool(broker.hosts)
                            if online and (profile/'renderer-ready.json').is_file():break
                            time.sleep(.02)
                        self.assertTrue(online,'Original Host did not register its Browser executor')
                        common={'sessionId':'owned-browser-probe','workspaceKey':str(self.work),'workspacePath':str(self.work),
                                'clientMode':'desktop-continuous','sessionContext':'live'}
                        serial=0
                        def dispatch(method,params,workspace=None):
                            nonlocal serial
                            serial+=1;params={'requestId':'browser-fixture-'+str(serial),**params}
                            return broker.dispatch('owned-browser-'+str(serial),method,params,workspace or str(self.work),self.bridge,cancelled=cancelled)
                        descriptors=dispatch('list',common)
                        target=next(row for row in descriptors if row['type']=='iab')
                        base={**common,'browserId':target['id'],'browserGeneration':target['generation'],'controlScopeId':'owned-browser-scope'}
                        def execute(command):
                            value=dispatch('execute',{**base,'command':command})
                            self.assertTrue(value['ok'],value);return value
                        execute({'method':'openScope'})
                        tab=execute({'method':'newTab'})['tab']['tabId']
                        target_url=self.server.origin+'/assets/browser-probe.html'
                        execute({'method':'navigate','tabId':tab,'url':target_url+'?private=1#local'})
                        snapshot=execute({'method':'snapshot','tabId':tab})
                        self.assertIn('Original browser reverse proof',json.dumps(snapshot))
                        ambient=broker.ambient(common['sessionId'],str(self.work),self.bridge)
                        self.assertEqual(ambient,{'browser':{'tabCount':1,'currentUrl':target_url}})
                        self.assertIsNone(broker.ambient('different-session',str(self.work),self.bridge))
                        if not native_browser and not app_navigation:
                            from urllib.parse import quote
                            from workspace_context import WorkspaceContexts
                            from omlx import ModelError
                            other=self.work.parent/'browser-project'
                            other.mkdir()
                            secondary=str(other.resolve())
                            project=self.call('project','saveProject',{'roots':[secondary]})
                            contexts=self.server.workspace_contexts=WorkspaceContexts(self.server)
                            contexts.select(quote(secondary,safe=''))
                            scope={**common,'workspacePath':secondary,'workspaceKey':secondary}
                            target2=next(row for row in dispatch('list',scope,secondary) if row['type']=='iab')
                            second={**scope,'browserId':target2['id'],'browserGeneration':target2['generation'],
                                    'controlScopeId':'owned-project-2'}
                            def execute2(command):
                                result=dispatch('execute',{**second,'command':command},secondary)
                                self.assertTrue(result['ok'],result)
                                return result
                            self.assertIsNone(broker.ambient(common['sessionId'],secondary,self.bridge))
                            execute2({'method':'openScope'})
                            tab2=execute2({'method':'newTab'})['tab']['tabId']
                            execute2({'method':'navigate','tabId':tab2,'url':'about:blank'})
                            self.assertEqual(broker.ambient(common['sessionId'],secondary,self.bridge),
                                             {'browser':{'tabCount':1,'currentUrl':'about:blank'}})
                            self.assertEqual(broker.ambient(common['sessionId'],str(self.work),self.bridge),ambient)
                            execute2({'method':'releaseScope','closeTabs':True})
                            self.call('project','deleteProject',project['id'])
                            with self.assertRaises(ModelError) as expired:dispatch('list',scope,secondary)
                            self.assertEqual(expired.exception.code,'browser_host_unavailable')
                        execute({'method':'releaseScope','closeTabs':True})
                        value={'originalBrowserGuest':True,'originalMainEngine':True,'commands':serial,'modelInferenceRequests':0}
                        if app_navigation:
                            scope={'workspacePath':str(self.work),'sessionId':'owned-app-navigation'}
                            self.call('agent','createSession',{**scope,'mode':'yolo','model':{'providerId':'oMLX','modelId':'fixture-model'}},executor='zcode')
                            # A blank prewarmed session is deliberately absent from the task index.
                            self.call('agent','sendPrompt',{**scope,'inputId':'navigation-proof',
                                'content':'Return the fixed native response.',
                                'modelSelection':{'providerId':'oMLX','modelId':'fixture-model'}},executor='zcode')
                            end=time.monotonic()+12
                            while time.monotonic()<end:
                                tree=self.call('project','readTree',{})
                                if any(row['taskId']==scope['sessionId'] for row in tree['tasks']):break
                                time.sleep(.04)
                            self.assertTrue(any(row['taskId']==scope['sessionId'] for row in tree['tasks']),tree)
                            (profile/'navigation-target.json').write_text(json.dumps(scope))
                            end=time.monotonic()+6
                            while time.monotonic()<end and not (profile/'navigation-ready.json').is_file():time.sleep(.02)
                            self.assertTrue((profile/'navigation-ready.json').is_file(),'Created task did not reach the original renderer directory through its real events')
                            navigation=dispatch('appControl.openSession',{'session':{'kind':'app','sourceServerId':'local',**scope},
                                'binding':{'connectionId':'owned-canonical-navigation','sourceServerId':'local'}})
                            self.assertEqual(navigation['status'],'opened',navigation)
                            value.update(originalAppControlNavigation=True,navigation=navigation)
                        if native_browser:
                            from test_native_browser_reverse import install_browser_list_fixture,BROWSER_LIST_CODE
                            from native_protocol_owner import NativeProtocolOwner
                            scope={'workspacePath':str(self.work),'sessionId':'actual-native-browser-main'}
                            self.call('agent','createSession',{**scope,'mode':'yolo','model':{'providerId':'oMLX','modelId':'fixture-model'}},executor='zcode')
                            code=BROWSER_LIST_CODE.replace('nodeRepl.write(await agent.browsers.list());',
                                'const browser=await agent.browsers.get("iab");const tab=await browser.tabs.new();'
                                +'await tab.goto('+json.dumps(self.server.origin+'/assets/browser-probe.html')+');'
                                +'await tab.playwright.waitForLoadState({state:"domcontentloaded"});'
                                +'nodeRepl.write(await tab.playwright.domSnapshot());await tab.close();')
                            phase=install_browser_list_fixture(self.model,code)
                            reverse=[];forward=NativeProtocolOwner.forward_request
                            def observe(owner,actor,packet):
                                reverse.append((packet['id'],packet['method']))
                                return forward(owner,actor,packet)
                            with patch.object(NativeProtocolOwner,'forward_request',observe):
                                self.call('agent','sendPrompt',{**scope,'inputId':'actual-browser-main-request',
                                    'content':'Inspect only the owned neutral local Browser fixture.',
                                    'modelSelection':{'providerId':'oMLX','modelId':'fixture-model'}},executor='zcode')
                                end=time.monotonic()+18;run=None
                                while time.monotonic()<end and not cancelled.is_set():
                                    rows=self.server.runs.snapshot()['runs'] if self.server.runs else []
                                    run=next((row for row in rows if row['requestId']=='actual-browser-main-request'),None)
                                    if run and run['state']!='running':break
                                    time.sleep(.03)
                            self.assertEqual(phase,['search','browser'],(run and (run['state'],run.get('error')),len(self.model.calls),reverse[-4:]));self.assertEqual(run['state'],'completedSuccess',run)
                            self.assertTrue(any(method=='interaction/browserList' for _,method in reverse),reverse)
                            self.assertTrue(any(method=='interaction/browserExecute' for _,method in reverse),reverse)
                            frames=list(self.server.runs.events('actual-browser-main-request'))
                            self.assertTrue(any(frame.get('name')=='mcp__node_repl__js' and frame.get('state')=='succeeded' and 'Original browser reverse proof' in frame.get('result','') for frame in frames),
                                [{key:str(frame.get(key,''))[:1800] for key in ('name','state','result')} for frame in frames if frame.get('kind')=='tool' and frame.get('state')!='running'])
                            value.update(actualNativeReverse=True,originalNodeRepl=True,nativeReverseRequests=len(reverse),mockModelRequests=len(self.model.calls))
                    except Exception as error:value={'error':str(error),'traceback':traceback.format_exc()}
                    (profile/'browser-result.json').write_text(json.dumps(value))
                browser_thread=threading.Thread(target=exercise,daemon=True);browser_thread.start()
            try:result=subprocess.run([str(runtime),str(ROOT/'backend/natsum-electron/bootstrap.mjs')],env=env,capture_output=True,text=True,timeout=45)
            finally:
                cancelled.set()
                if browser_thread:browser_thread.join(5)
            failure=profile/'failure.json'
            self.assertEqual(result.returncode,0,(failure.read_text() if failure.exists() else '')+' HTTP metadata: '+str(responses[-20:])+result.stderr[-3500:]+result.stdout[-1500:])
            proof=json.loads((profile/'product-result.json').read_text())
            self.assertTrue(proof['productBootstrapRuntimeVerified']);self.assertEqual(proof['readyHosts'],1)
            self.assertTrue(proof['runtimeConnected']);self.assertTrue(all(row['status']==200 for row in proof['nativeApi']))
            self.assertTrue(proof['canonicalProjectChannel']);self.assertTrue(proof['originalGenUiStateChannel'])
            self.assertTrue(proof['originalMainSandboxRendered']);self.assertTrue(proof['originalSupervisorLogs'])
            self.assertFalse(proof['canonicalOwnerStopped'])
            if browser:self.assertTrue(proof['browserProof']['originalBrowserGuest'])
        self.assertEqual(server_errors,[])
        self.assertFalse([path for path,status in responses if status==404])
        if not native_browser:
            generations=[p for p,_ in self.model.calls if p.endswith(('/chat/completions','/messages','/responses'))]
            self.assertEqual(len(generations),1 if app_navigation else 0)
    def test_local_plugin_marketplace(self):
        # This market lives in the isolated test profile. All install and uninstall
        # requests go through the same ZCode control process used by the window.
        market=Path(self.temp.name)/'local-market'
        source=ROOT/'frontend/gloom-app/packages/desktop/test/e2e/fixtures/fs/plugins/plugin-extension-mention/e2e-ext-mention'
        plugin=market/'plugins/e2e-ext-mention'
        shutil.copytree(source,plugin)
        (plugin/'.gloom-plugin').rename(plugin/'.claude-plugin')
        manifest=market/'.claude-plugin/marketplace.json'
        manifest.parent.mkdir()
        manifest.write_text(json.dumps({'name':'test-market','owner':{'name':'Test'},
            'plugins':[{'name':plugin.name,'version':'1.0.0','source':'./plugins/'+plugin.name}]}))
        def op(name,**args):
            result=self.call('pluginManagement',name,{'workspacePath':str(self.work),**args},executor='zcode')
            if isinstance(result,dict):
                self.assertFalse([d for d in result.get('diagnostics',[]) if d.get('severity')=='error' and d.get('pluginId',ident)==ident])
            return result
        ident=plugin.name+'@test-market'
        op('addPluginMarketplace',source=str(market))
        op('installPlugin',pluginName=plugin.name,marketplace='test-market',scope='user')
        op('setPluginEnabled',pluginId=ident,enabled=True,scope='user')
        def enabled():
            return next(row['enabled'] for row in op('listPlugins')['plugins'] if row['id']==ident)
        self.assertTrue(enabled())
        self._verify_mentions(ident)
        op('setPluginEnabled',pluginId=ident,enabled=False,scope='user')
        self.assertFalse(enabled())
        op('uninstallPlugin',pluginId=ident,removeCache=True)
        op('removePluginMarketplace',marketplace='test-market')
        self.assertNotIn(ident,[p['id'] for p in op('listPlugins')['plugins']])
    def test_original_supervisor_pairs_reloads_and_disposes_real_host_processes(self):
        # Load Gloom's unmodified extension in a temporary ZCode profile. Exercise
        # the real composer mention command both before and after a host reload.
        base=Path(self.server.data_root)
        src=ROOT/'frontend/gloom-app/packages/desktop/test/e2e/fixtures/fs/plugins/plugin-extension-mention/e2e-ext-mention'
        plugin=base/'e2e-ext-mention'
        shutil.copytree(src,plugin)
        (plugin/'.gloom-plugin').rename(plugin/'.zcode-plugin')
        config=base/'kernel-homes/zcode/.zcode/cli/config.json'
        config.parent.mkdir(parents=True,exist_ok=True)
        config.write_text(json.dumps({'features':{'mcp':True},'plugins':{'enabled':True,'dirs':[str(plugin)],
            'enabledPlugins':{'e2e-ext-mention@inline':True}}}))
        self.call('session', 'createSession', {
            'workspacePath': str(self.work), 'sessionId': 'electron-owner-fixture',
            'model': {'providerId': 'oMLX', 'modelId': 'fixture-model'}}, executor='zcode')
        # The normal original plugin owner queries that already-initialized CLI.
        self.call('pluginManagement', 'listPlugins', {'workspacePath': str(self.work)}, executor='zcode')
        self._verify_mentions('e2e-ext-mention@inline')

    def _verify_mentions(self,ident):
        runtime = ROOT/'runtime/deps/electron/darwin-arm64/Electron.app/Contents/MacOS/Electron'
        with tempfile.TemporaryDirectory(prefix='natsum-electron-owner-') as directory:
            profile = Path(directory).resolve()
            env = dict(os.environ,NATSUM_FIXTURE_PLUGIN=ident)
            env.pop('ELECTRON_RUN_AS_NODE', None)
            env.update(NATSUM_ELECTRON_OWNER_FIXTURE=str(profile), GLOOM_DATA_BASE_DIR=str(profile),
                       NATSUM_ELECTRON_OWNER_CONTEXT=json.dumps({
                           'origin': self.server.origin, 'workspace': str(self.work),
                           'profile': str(Path(self.server.data_root)/'features'),
                           'ownerPid': os.getpid(), 'capability': self.server.internal_capability}))
            result = subprocess.run([str(runtime), str(ROOT/'backend/natsum-electron/extension-supervisor-fixture.mjs')],
                                    env=env, capture_output=True, text=True, timeout=30)
            failure = profile/'failure.json'
            self.assertEqual(result.returncode, 0, (failure.read_text() if failure.exists() else '')+result.stderr[-4000:])
            self.assertFalse(failure.exists(), failure.read_text() if failure.exists() else '')
            proof = json.loads((profile/'result.json').read_text())
            self.assertEqual([row['gen'] for row in proof['generations']], [1, 2])
            self.assertTrue(proof['disposed'])
            self.assertEqual([g['mentions'] for g in proof['generations']],[3,3])
            catalog=json.loads((ROOT/'backend/natsum-electron/dist/service-catalog.json').read_text())
            ports={'extensions','extensionViews','extensionGrants','genUi','pluginUiBridge','pluginUiSampling','pluginUiAppTools'}
            exposed={row['service'] for row in catalog if row['service'] in ports}
            self.assertEqual(exposed,ports)
            bindings=[row['service']+'.'+key for row in catalog if row['service'] in ports for key in row['members']]
            self.assertTrue(all(row['members'] for row in catalog if row['service'] in ports))
            for generation in proof['generations']:
                self.assertCountEqual(generation['hostBindings'],bindings)
        self.assertFalse([path for path, _ in self.model.calls if path.endswith(('/chat/completions', '/messages', '/responses'))])
