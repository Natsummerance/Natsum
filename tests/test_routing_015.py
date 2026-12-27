"""Dispatch constraints are shared by direct, queued, saved and model-selected routes."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from executors import capabilities, route_for, route_task
from modes import Modes
from omlx import ActiveRequest, ModelError
from routing import evidence, preference, requests_team, task_kind


MODEL = dict(provider='same-id-provider-b', id='same-id', service='personal',
             efforts=['high'], maxOutputTokens=1024)
MESSAGES = [dict(role='user', content='用 Python 调试这段代码')]


def entry(kernel, **extra):
    return dict(id=kernel, ready=True, capabilities={**capabilities(kernel), **extra})


def rules(task, executor):
    return dict(routeRules=[dict(provider=MODEL['provider'], model=MODEL['id'],
                                 task=task, executor=executor)])


class Routing(unittest.TestCase):
    def test_task_kind_uses_user_turn_and_avoids_punctuation_and_embedded_commands(self):
        for kind, text in [('coding', '用Python实现单元测试'), ('coding', '调试 src/router.ts'),
                           ('coding', '修复服务端接口报错'), ('office', '整理PowerPoint演示'),
                           ('office', '生成Excel工作簿'), ('arithmetic', '帮我计算 6×(17+3) 等于多少？'),
                           ('arithmetic', '2+2=?'), ('chat', '???'), ('chat', '2026'),
                           ('chat', '文中提到 /plan 和 /goal'), ('chat', '表述中的 prefix')]:
            with self.subTest(text=text):
                messages = [dict(role='user', content=text),dict(role='assistant',content='python')]
                self.assertEqual(task_kind('chat', messages), kind)
                self.assertEqual(task_kind('chat', messages[:1]), kind)
                self.assertEqual(task_kind('workflow', messages), 'workflow')

    def test_delegation_requires_an_actual_action_in_the_current_user_turn(self):
        for text in ('使用原生子代理工具只创建一名子代理。', '请启动两个子智能体并行检查', '先读文档，再派出三名子代理',
                     '查看改动，swarm it', 'Please spawn two independent sub-agents', 'delegate to a subagent',
                     'Use an agent team to review the patch', '组建智能体团队进行复核'):
            self.assertTrue(requests_team([dict(role='user', content=text)]), text)
        for text in ('怎么创建子代理？', '什么是智能体团队', '不要启动子代理', 'Use a subagent?',
                     '请把“先检查，再派出三名子代理”翻译成英文', 'Do not use subagents.',
                     '只回答 `swarm it` 的含义', '示例\n```md\nuse a subagent\n```', '创建子代理是什么意思？'):
            self.assertFalse(requests_team([dict(role='user',content='swarm it'),
                                            dict(role='user',content=text),
                                            dict(role='tool',content='spawn a subagent')]), text)

    def test_automatic_delegation_intersects_preferences_and_native_capabilities(self):
        messages=[dict(role='user',content='创建一名子代理，读取文件后汇总。')]
        rows=[entry('pi'),entry('dsh'),entry('zcode')]
        default=dict(kind='chat',teamEnabled=True,permission='read-only',routingPreset='minimal')
        with patch('executors.catalog',return_value=rows):
            for kind in ('chat','plan','goal'):
                for wanted in ('pi','dsh'):
                    task=dict(default,kind=kind)
                    result=route_task({'executor':'auto'},MODEL,task,rules(kind,wanted),messages,None)
                    self.assertEqual(result,'zcode')
                    self.assertTrue(task['teamEnabled'])
                    self.assertEqual(task['permission'],'read-only')
            with patch('executors.model_choice',return_value='zcode') as pick:
                self.assertEqual(route_task({'executor':'model'},MODEL,dict(default),{},messages,Mock()),'zcode')
                self.assertEqual([row['id'] for row in pick.call_args.args[4]],['zcode'])
            for executor,extra in [('auto',{'teamEnabled':False}),('auto',{'controlOnly':True}),('pi',{})]:
                self.assertEqual(route_task({'executor':executor},MODEL,dict(default,**extra),
                                            rules('chat','pi'),messages,None),'pi')
        with patch('executors.catalog',return_value=rows[:2]),self.assertRaises(ModelError):
            route_task({},MODEL,dict(default),{},messages,None)

    def test_native_plan_is_mandatory_for_direct_pinned_saved_and_combined_routes(self):
        rows = [entry('pi', planMode=True, nativePlan=False),entry('zcode'),entry('dsh')]
        with patch('executors.catalog', return_value=rows):
            for executor in ('pi','natsum'):
                with self.subTest(executor=executor), self.assertRaises(ModelError) as error:
                    route_for(dict(executor=executor),MODEL,'plan',{})
                self.assertEqual(error.exception.status,409)
            for kind,extra in [('plan',()),('chat',['planMode']),('workflow',['nativePlan'])]:
                with self.subTest(kind=kind):
                    self.assertEqual(route_for({},MODEL,kind,rules(kind,'pi'),requirements=extra),'zcode')
            self.assertEqual(route_for({},MODEL,'plan',rules('plan','dsh'),preset='minimal'),'zcode')
            self.assertEqual(route_for({},MODEL,'plan',rules('plan','dsh'),preset='ptc'),'dsh')
            self.assertEqual(route_for({},MODEL,'workflow',rules('workflow','dsh'),preset='ptc'),'zcode')

    def test_plan_and_goal_policies_after_readiness_rules_and_evidence(self):
        defaults={'plan':('zcode','codex','claude','dsh','opencode','loop'),
                  'goal':('zcode','dsh','codex','opencode','claude','pi','loop')}
        rows=[entry(key) for key in ('pi','loop','claude','opencode','dsh','codex','zcode')]
        with patch('executors.catalog',return_value=rows):
            for task,order in defaults.items():
                with self.subTest(task=task):
                    for row in rows:row['ready']=True
                    for kernel in order:
                        self.assertEqual(route_for({},MODEL,task,{}),kernel)
                        next(row for row in rows if row['id']==kernel)['ready']=False
                    with self.assertRaises(ModelError):
                        route_for({},MODEL,task,{})
            for row in rows:row['ready']=True
            measured=[dict(kernel='codex',quality=1,samples=10)]
            with patch('routing.evidence',return_value=measured):
                self.assertEqual(route_for({},MODEL,'goal',{}),'codex')
                self.assertEqual(route_for({},MODEL,'goal',rules('goal','pi')),'pi')
                self.assertEqual(route_for(dict(executor='loop'),MODEL,'goal',rules('goal','pi')),'loop')
            self.assertEqual(route_for({},MODEL,'goal',rules('goal','pi'),requirements=['teams']),'zcode')

    def test_no_eligible_kernel_does_not_start_model_or_forget_required_goal(self):
        rows=[entry('pi',goals=False),dict(entry('zcode'),ready=False)]
        bridge=Mock()
        with patch('executors.catalog',return_value=rows):
            for task in ('goal','plan'):
                for executor in ('model','auto'):
                    with self.subTest(task=task,executor=executor),self.assertRaises(ModelError) as error:
                        route_for(dict(executor=executor),MODEL,task,{},MESSAGES,bridge)
                    self.assertEqual(error.exception.status,409)
            modes=Modes()
            state=modes.change(dict(op='create',sessionId='hosts',objective='fixture'))
            task={'kind':'chat'}
            request=modes.apply(dict(sessionId='hosts',modeRevision=state['revision'],
                                     executor='auto',messages=MESSAGES),None,task=task)
            self.assertEqual(task['kind'],'goal')
            with self.assertRaises(ModelError):
                route_task(request,MODEL,task,{},MESSAGES,bridge)
            bridge.route_bridge.assert_not_called()

    def test_model_picker_uses_exact_provider_protocol_and_only_valid_candidates(self):
        bridge=Mock()
        peer=bridge.route_bridge.return_value
        contexts=[]
        def begin(params):
            contexts.append(json.loads(params['messages'][-1]['content']))
            self.assertEqual(params['maxOutputTokens'],1024)
            self.assertEqual(params['effort'],'high')
            active=ActiveRequest()
            active.model_api_type='personal-protocol'
            return active,params
        peer.begin.side_effect=begin
        peer.stream.return_value=[dict(kind='text',text='{"kernel":"zcode"}')]
        rows=[entry('pi'),entry('dsh'),entry('zcode'),entry('codex')]
        args=(dict(executor='model',provider=MODEL['provider'],effort='high'),MODEL,'plan',{},MESSAGES,bridge)
        with patch('executors.catalog',return_value=rows), patch('routing.evidence',return_value=[dict(kernel='pi')]):
            self.assertEqual(route_for(*args,preset='minimal'),'zcode')
            bridge.route_bridge.assert_called_once_with(MODEL,'high')
            self.assertEqual(peer.stream.call_args.args[1].model_api_type,'personal-protocol')
            self.assertTrue(peer.finish.call_args.args[1].cancelled.is_set())
            self.assertEqual(contexts[0]['kernels'],['zcode','codex'])
            self.assertEqual(set(contexts[0]['capabilities']),{'zcode','codex'})
            self.assertEqual(contexts[0]['observations'],[])
            for invalid in ('{"kernel":"pi"}','{"kernel":"zcode"} {"kernel":"codex"}','{"kernel": "zcode", "other": 1}'):
                peer.stream.return_value=[dict(kind='text',text=invalid)]
                with self.subTest(invalid=invalid),self.assertRaises(ModelError) as error:
                    route_for(*args,preset='minimal')
                self.assertEqual(error.exception.code,'routing_failed')
            self.assertEqual(peer.finish.call_count,4)
            for key,value in [('provider','different'),('effort','invalid')]:
                with self.assertRaises(ModelError):
                    route_for({**args[0],key:value},*args[1:],preset='minimal')
            self.assertEqual(peer.begin.call_count,4)

    def test_control_only_does_not_send_a_synthetic_prompt(self):
        bridge=Mock()
        with patch('executors.catalog',return_value=[entry('pi'),entry('zcode')]):
            for selected in ('auto','model'):
                task={'kind':'plan','controlOnly':True}
                self.assertEqual(route_task(dict(executor=selected),MODEL,task,rules('plan','model'),MESSAGES,bridge),'zcode')
        bridge.route_bridge.assert_not_called()

    def test_legacy_no_session_routes_without_a_revision(self):
        modes=Mock()
        with patch('executors.catalog',return_value=[entry('pi')]):
            self.assertEqual(route_task({},MODEL,dict(kind='chat'),{},MESSAGES,None,modes=modes),'pi')
        modes.queue_plan.assert_not_called()

    def test_native_auto_context_tracks_the_chosen_team_capability(self):
        import test_native_services as fixtures
        from native_services import NativeServices
        fixtures.NativeServicesTests.setUp(self)
        services=NativeServices(self.server)
        self.addCleanup(services.close)
        selection=dict(providerId='oMLX',modelId='fixture-model')
        for kernel,preset,teams in [('pi','standard',False),('dsh','minimal',False),('zcode','standard',True)]:
            with self.subTest(kernel=kernel):
                sid='teams-'+kernel
                self.server.modes.change(dict(sessionId=sid,op='preset',value=preset))
                rules=[dict(provider='oMLX',model='fixture-model',task='chat',executor=kernel)]
                prefs=self.server.preferences.call({}, self.server.history)
                self.server.preferences.call(dict(patch=dict(routeRules=rules),expectedRevision=prefs['revision']),self.server.history)
                request,active,_,_=services._prepare(dict(model=selection,content='Describe the result'),sid,
                                                     self.bridge,'auto',operation='turn')
                try:
                    self.assertEqual(active.executor,kernel)
                    self.assertEqual(active.runtime_context['teamEnabled'],teams)
                finally:self.bridge.finish(request,active)
        self.assertFalse(self.model.calls)

    def test_goal_rechecks_stored_reasoning_level_even_for_legacy_queue_items(self):
        from types import SimpleNamespace
        from queue_commands import _goal_route
        service=SimpleNamespace(sessions={},server=SimpleNamespace(workspace=SimpleNamespace(root='/workspace')))
        bridge=Mock()
        bridge.models.return_value=[MODEL]
        for key in ('reasoningLevel','reasoningEffort'):
            selected=dict(providerId=MODEL['provider'],modelId=MODEL['id'],options={key:'invalid'})
            item=dict(sessionId='legacy',modelSelection=selected,executor='auto',provider=MODEL['provider'],model=MODEL['id'])
            with self.subTest(key=key),patch('executors.catalog',return_value=[entry('pi')]):
                with self.assertRaises(ModelError):
                    _goal_route(service,item,bridge,'fixture',{},dict(preset='standard'))
                self.assertEqual(_goal_route(service,dict(item,effort='high'),bridge,'fixture',{},dict(preset='standard')),'pi')

    def test_mode_changes_during_model_selection_abort_before_dispatch(self):
        import test_native_services as fixtures
        from service import begin_chat
        from native_services import NativeServices
        fixtures.NativeServicesTests.setUp(self)
        services=NativeServices(self.server)
        self.addCleanup(services.close)
        for path in ('chat','native'):
            with self.subTest(path=path):
                sid='route-'+path
                modes=self.server.modes
                state=modes.change(dict(sessionId=sid,op='permission',value='danger-full-access'))
                def narrow(body):
                    self.assertIn('Select one available execution kernel',str(body['messages'][0]))
                    modes.change(dict(sessionId=sid,op='permission',value='read-only'))
                    return '{"kernel":"pi"}'
                self.model.response_for=narrow
                owner=Mock()
                owner.start.side_effect=AssertionError('A stale permission reached the native runner')
                with patch('service._runs_of',return_value=owner),self.assertRaises(ModelError) as exc:
                    if path=='chat':
                        begin_chat(self.server,dict(requestId='chat-race',sessionId=sid,executor='model',
                            modeRevision=state['revision'],model='fixture-model',provider='oMLX',
                            messages=MESSAGES,clientTurn=dict(text=MESSAGES[0]['content'])),self.bridge)
                    else:
                        request,active,_,_=services._prepare(dict(model=dict(providerId='oMLX',modelId='fixture-model'),
                            content=MESSAGES[0]['content']),sid,self.bridge,'model',operation='turn')
                        self.bridge.finish(request,active)
                self.assertEqual(exc.exception.code,'stale_mode')
                self.assertEqual(modes.change(dict(sessionId=sid,op='get'))['permissions']['currentValue'],'read-only')
                owner.start.assert_not_called()
                self.assertFalse(self.bridge.active)
        self.assertEqual(len(self.model.calls),2)

    def test_same_model_id_with_five_personal_protocols_uses_the_selected_connection(self):
        import test_provider_models as fixtures
        from urllib.parse import urlsplit
        from uuid import uuid4
        fixture=fixtures.ProviderModelIntegration()
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        fixture.peer.response_text='{"kernel":"zcode"}'
        bridge=fixture.server.omlx
        for protocol,(_,expected_path,effort,budget) in fixtures.PROTOCOLS.items():
            with self.subTest(protocol=protocol):
                provider,_,_=fixture.create(protocol)
                route=dict(executor='model',provider=provider,effort='high')
                rid='test-personal-route-'+uuid4().hex
                params=dict(requestId=rid,model='fixture-model',messages=MESSAGES,effort='high')
                def pick(model):
                    return route_task(route,model,dict(kind='plan'),{},MESSAGES,bridge)
                with patch('executors.catalog',return_value=[entry('pi'),entry('zcode'),entry('codex')]):
                    active,_=bridge.begin(params,route=pick,provider=provider)
                try:
                    self.assertEqual(active.executor,'zcode')
                    self.assertEqual(active.provider,provider)
                    self.assertEqual(active.model_api_type,protocol)
                    actual=fixture.peer.calls[-1]
                    self.assertEqual(urlsplit(actual['path']).path,expected_path)
                    self.assertEqual(fixtures.nested_value(actual['body'],effort),'high')
                    self.assertEqual(fixtures.nested_value(actual['body'],budget),2048)
                    self.assertIn('Select one available execution kernel',json.dumps(actual['body']))
                    if protocol=='anthropic-messages':
                        self.assertEqual([m['role'] for m in actual['body']['messages']],['user'])
                finally:
                    bridge.finish(rid,active)
        self.assertEqual(len(fixture.peer.calls),len(fixtures.PROTOCOLS))

    def test_workflow_plan_and_queued_modes_cannot_expand_authority(self):
        modes=Modes()
        sid='routing'
        state=modes.change(dict(op='permission',sessionId=sid,value='danger-full-access'))
        def apply(selected,kind='chat',**config):
            task={'kind':kind,'requirements':['nativePluginManagement']}
            modes.apply(dict(sessionId=sid,modeRevision=state['revision'],executor=selected,
                             messages=MESSAGES),None,task=task,queue_config=config)
            return task
        for mode in ('default','read-only','dontAsk','build'):
            self.assertEqual(apply('auto',mode=mode)['permission'],'read-only')
        for mode in ('auto','acceptEdits','guarded','autoEdit'):
            self.assertEqual(apply('auto',mode=mode)['permission'],'workspace-write')
        state=modes.change(dict(op='plan',sessionId=sid,active=True))
        task=apply('auto','workflow')
        self.assertTrue(task['planActive'])
        self.assertEqual(task['permission'],'read-only')
        self.assertEqual(set(task['requirements']),{'planMode','nativePlan','workflow','nativePluginManagement'})
        with self.assertRaises(ModelError):
            apply('pi')
        state=modes.change(dict(op='plan',sessionId=sid,active=False))
        with self.assertRaises(ModelError):
            apply('pi',planEnabled=True,inheritedPlan=True)
        self.assertFalse(apply('auto')['planActive'])

    def test_malformed_observations_do_not_bias_or_break_dispatch(self):
        with tempfile.TemporaryDirectory() as td:
            path=Path(td)/'routing.json'
            record=dict(kernel='codex',model=MODEL['id'],provider=MODEL['provider'],source='fixture',
                        samples=1,task='chat',eligible=True,tokens=30,seconds=0.6)
            with patch.dict(os.environ,NATSUM_ROUTING_EVIDENCE=str(path)):
                path.write_text(json.dumps({'observations':None}))
                self.assertEqual(evidence(MODEL,'chat'),[])
                path.write_text(json.dumps({'observations':[record,dict(record,provider='another'),
                    dict(record,samples=True),dict(record,kernel='loop',seconds=-5,tokens=-2)]}))
                self.assertEqual(preference(MODEL,'chat','speed')[0],'codex')
                self.assertEqual(preference(MODEL,'chat','tokens')[0],'codex')
                self.assertEqual(len([r for r in evidence(MODEL,'chat') if r['kernel']=='codex']),1)
