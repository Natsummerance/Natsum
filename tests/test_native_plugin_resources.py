"""Original Gloom services, SDK stdio server and an isolated Natsum owner."""
from concurrent.futures import ThreadPoolExecutor
import time
import json
import os
from pathlib import Path
import subprocess
import unittest

import test_native_services as fixtures
import test_native_sandbox_input as sandbox


class PluginResources(unittest.TestCase):
    setUp = fixtures.NativeServicesTests.setUp
    call = fixtures.NativeServicesTests.call

    def activate(self):
        sandbox.SandboxInputTests.enable_plugin(self)
        plugin = Path(self.server.data_root)/'e2e-mcp-viewer'
        meta = plugin/'.zcode-plugin/plugin.json'
        config = json.loads(meta.read_text())
        # The SDK runs under the same profile as the real plugin. Do not
        # require write access to its separately installed source directory.
        self.trace = Path(self.server.data_root)/'kernel-homes/zcode/sdk-events.jsonl'
        config['mcpServers']['resources'] = dict(type='stdio',command='node',
            args=[str(fixtures.ROOT/'tests/native-plugin-resource-sdk.mjs'),str(self.trace)])
        config['ui']['surfaces'].append(dict(id='resources',title='SDK resources',server='resources',
            resourceUri='ui://e2e-mcp-viewer/resources.html',availability='session'))
        meta.write_text(json.dumps(config))

    def exercise(self,kernel):
        self.activate()
        sid = 'plugin-resources'
        scope = dict(workspacePath=str(self.work),sessionId=sid)
        models = self.bridge.models()
        self.bridge.models=lambda:[{**r,'name':'Fixture model','efforts':['low','high'],'defaultEffort':'high'} for r in models]
        selection=dict(providerId='oMLX',modelId='fixture-model',options={'reasoningLevel':'high'})
        self.call('session','createSession',{**scope,'model':selection},executor=kernel)
        owner=dict(workspace=str(self.work),profile=str(Path(self.server.data_root)/'features'),ownerPid=os.getpid(),
                   capability=self.server.internal_capability,origin=self.server.origin)
        offered=[]
        def select(body):
            tools=[t.get('function',t).get('name','') for t in body.get('tools',[])]
            names=[name for name in tools if name.startswith('app__')]
            offered.append((len(tools),names))
            if len(offered)==1 and names:return names[0],{'key':'selection'},None
        self.model.tool_selector=select
        with ThreadPoolExecutor(max_workers=1) as pool:
            proc=pool.submit(subprocess.run,['node','tests/native-plugin-resources-host.mjs'],cwd=fixtures.ROOT,
                input=json.dumps(dict(owner=owner,kernel=kernel,sid=sid,trace=str(self.trace))),text=True,
                capture_output=True,timeout=65,env={'PATH':os.environ['PATH'],'HOME':str(self.work)})
            seen=set()
            while not proc.done():
                runs=self.server.runs
                pending=runs.pending('question',sid) if runs else []
                if not pending or pending[0]['id'] in seen:
                    time.sleep(.05)
                    continue
                item=pending[0]
                seen.add(item['id'])
                self.assertTrue(item['requestId'].startswith('sandbox-tool-'))
                self.assertIn('wait_for_cancel',item['questions'][0]['detail'])
                self.server.questions.respond({'requestId':item['requestId'],'id':item['id'],'answers':{'decision':'allow_once'}})
            result=proc.result()
        self.assertEqual(result.returncode,0,str(offered)+' '+result.stderr[-1550:]+result.stdout[-450:])
        methods = [json.loads(line)[0] for line in self.trace.read_text().splitlines()]
        self.assertEqual(methods.count('resources/subscribe'),1)
        self.assertEqual(methods.count('resources/unsubscribe'),1)
        self.assertFalse(self.server.native_services._zcode_ui_instances)
        self.assertFalse(self.server.zcode_control.sandbox_sessions)
        self.assertEqual(methods.count('cancelled'),1)
        self.assertFalse(self.server.zcode_control.plugin_ui.channels)
        for actor in self.server.native_services._actors(sid,'zcode'):
            self.assertFalse(actor.plugin_ui.channels)
        if kernel=='zcode':
            runs=self.server.runs
            with runs.lock:
                self.assertTrue(runs.lock.wait_for(lambda:any(r['done'] for r in runs.rows.values()),timeout=12))
                self.assertFalse(any(event.get('method')=='v4/conversation/frame' for row in runs.rows.values()
                                     for event in row.get('events',[])))
            self.assertTrue(any('SDK-SUMMARY-OK' in json.dumps(body) for _,body in self.model.calls))
        else:self.assertFalse(self.model.calls)

    def test_fragmented_private_delivery_and_late_replay(self):
        import threading
        from native_plugin_live import PluginUiFeeds
        sid='plugin-wire'
        workspace={'workspacePath':str(self.work)}
        selection=dict(providerId='oMLX',modelId='fixture-model')
        self.call('session','createSession',{**workspace,'sessionId':sid,'model':selection})
        service=self.server.native_services
        snapshot=service.projection.conversation_snapshot(sid,service.epoch)
        instance=dict(runtimeId='sdk',generation=1,appIdentity='a'*64,token='test-token')
        recipient=dict(scopeId=instance['token'],generation=1,instance=instance)
        source=dict(pluginId='test',serverName='sdk')
        delta=dict(op='pluginUi.appToolCall',callId='private',toolName='read',
                   arguments={'key':'中'*420000},subscribers=[recipient],**source)
        wires=service._local('nativeProjection','buildConversationFrames',[dict(
            snapshot=snapshot,subscriptionId='feed',seq=1,sentAt=1000,deltas=[delta],deliveryKind='online')])
        self.assertGreater(len(wires),1)

        class Owner:
            lock=threading.Lock()
            closed=threading.Event()
            dirty=threading.Event()
            _zcode_ui_instances={(sid,instance['token']):dict(instance=instance,account=None,
                                                              attachment='window',**source)}
            conversation_subscriptions={
                'own':dict(sessionId=sid,attachment='window'),
                'other':dict(sessionId=sid,attachment='peer'),
                'legacy':dict(sessionId=sid,attachment=None),
                'pocket':dict(sessionId=sid,attachment='window',mobile=True)}

        owner=Owner()
        methods=[]
        def exchange(method,params):
            methods.append(method)
            if method.endswith('/unsubscribe'):
                self.assertTrue(feed.accept(wires[-1]))
            return {'ack':{'subscriptionId':'feed'}}
        feed=PluginUiFeeds(exchange)
        feed.attach(owner,sid,sid,workspace,instance)
        feed.attach(owner,sid,sid,workspace,instance)
        for wire in [wires[-1],*wires[:-1],{**wires[-1],'checksum':{}}]:
            self.assertTrue(feed.accept(wire))
        self.assertFalse(owner.dirty.is_set())
        for wire in wires+wires:self.assertTrue(feed.accept(wire))
        self.assertTrue(owner.dirty.is_set())
        self.assertEqual(owner.conversation_subscriptions['own']['pluginEvents'],[(None,delta)])
        for other in ('other','legacy','pocket'):
            self.assertNotIn('pluginEvents',owner.conversation_subscriptions[other])
        feed.release(instance['token'])
        feed.release(instance['token'])
        self.assertEqual(methods,['v4/conversation/subscribe','v4/conversation/unsubscribe'])
        self.assertFalse(feed.channels)
        owner.dirty.clear()
        for wire in wires:self.assertTrue(feed.accept(wire))
        self.assertFalse(owner.dirty.is_set())

    def test_managed_session(self):
        self.exercise('pi')

    def test_native_session(self):
        self.exercise('zcode')


if __name__ == '__main__':
    unittest.main()
