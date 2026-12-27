"""Durable native run ownership, detach/replay and interrupted-run recovery."""
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from history import History
from omlx import ActiveRequest, OmlxBridge, ModelError
from runs import Runs
from service import Server, Workspace


class RunOwnershipTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-run-owner-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);work=self.root/'workspace';work.mkdir()
        self.workspace=Workspace(str(work));self.addCleanup(self.workspace.close)
        self.server=SimpleNamespace(workspace=self.workspace,omlx=SimpleNamespace(finish=lambda *_:None))
        self.path=self.root/'history.sqlite'
        self.owner=Runs(self.server,self.path);self.addCleanup(self.owner.close)

    def start(self,name,stream,session='shared'):
        active=ActiveRequest();active.executor='pi'
        self.owner.start(name,session,active,{'model':'fixture','messages':[{'role':'user','content':'synthetic task'}]},stream,'oMLX','chat')
        return active

    def test_plan_exit_belongs_to_one_live_revision_and_preserves_access(self):
        from modes import Modes
        modes=self.server.modes=Modes()
        for kernel,frame in (
            ('dsh',dict(kind='native',method='session.event',params={'event':{'type':'plan/mode','data':{'active':False}}})),
            ('zcode',dict(kind='tool',name='ExitPlanMode',state='succeeded')),
            ('loop',dict(kind='native',method='session/update',params={'update':{'type':'tool_call_update','name':'exit_plan','status':'completed'}})),
            ('claude',dict(kind='native',event={'type':'system','subtype':'status','permissionMode':'default'}))):
            def change(op='get',**kw):
                return modes.change(dict(op=op,sessionId=kernel,**kw))
            change('permission',value='workspace-write')
            old=change('plan',active=True)['revision']
            active=SimpleNamespace(executor=kernel,plan_revision=old)
            row={'sessionId':kernel,'active':active,'done':False}
            self.owner._sync_plan(row,dict(kind='tool',name='ExitPlanMode',state='cancelled'))
            self.owner._sync_plan(row,{**frame,'executor':'other'})
            self.assertTrue(change()['plan']['active'])
            change('plan',active=False)
            revision=change('plan',active=True)['revision']
            self.owner._sync_plan(row,frame)
            self.assertTrue(change()['plan']['active'])
            active.plan_revision=revision
            self.owner._sync_plan(row,frame)
            self.owner._sync_plan(row,frame)
            final=change()
            self.assertFalse(final['plan']['active'])
            self.assertEqual(final['permissions']['currentValue'],'workspace-write')
            self.assertEqual(final['revision'],revision+1)

    def test_first_tool_position_survives_updates_replay_and_late_background(self):
        self.start('offsets',iter([
            {'kind':'reasoning','text':'🌕'},
            {'kind':'text','text':'先看🔎'},
            {'kind':'tool','name':'read','id':'first','state':'running','answerOffset':999},
            {'kind':'text','text':'中间'},
            {'kind':'tool','name':'read','id':'first','state':'succeeded','result':'ok'},
            {'kind':'tool','name':'read','id':'second','state':'succeeded','result':'ok'},
            {'kind':'text','text':'最后'},
            {'kind':'done'}]))
        events=list(self.owner.events('offsets'))
        self.assertEqual([(e['answerOffset'],e['reasoningOffset']) for e in events if e['kind']=='tool'],
                         [(4,2),(4,2),(6,2)])
        self.owner.publish_background('offsets',dict(kind='tool',id='second',name='read',state='succeeded',result='late'))
        history=History(str(self.path),str(self.workspace.root),None)
        try:
            saved=history.call({'op':'load','sessionId':'shared'})['turns'][0]
            self.assertEqual(saved['answer'],'先看🔎中间最后')
            self.assertEqual([t['answerOffset'] for t in saved['tools']],[4,6])
        finally:history.close()

    def test_tool_timestamps_follow_native_call_id_across_updates_and_replay(self):
        def tool(ident,state,**metadata):
            return dict(kind='tool',name='Agent',id=ident,state=state,**metadata)
        self.start('clock',iter([
            tool('a','running',started=1000),tool('b','running',started=1020),
            tool('a','running',started=1050,childSessionId='child-a'),
            tool('b','succeeded',started=1070,ended=1072,result='b'),
            tool('a','succeeded',ended=1120,result='a'),
            tool('c','succeeded',ended=1122,result='terminal only'),
            {'kind':'done'}]))
        frames=[e for e in self.owner.events('clock') if e['kind']=='tool']
        self.assertEqual([(e['id'],e.get('started')) for e in frames],
            [('a',1000),('b',1020),('a',1000),('b',1020),('a',1000),('c',None)])
        self.owner.publish_background('clock',tool('a','succeeded',started=1150,ended=1180,result='details'))
        def check(turn):
            a,b,c=turn['tools']
            self.assertEqual((a['started'],a['ended'],a['result'],a['childSessionId']),
                             (1000,1120,'details','child-a'))
            self.assertEqual((b['started'],b['ended']),(1020,1072))
            self.assertNotIn('started',c)
            self.assertEqual(c['ended'],1122)
        check(self.owner.snapshot()['runs'][0])
        history=History(str(self.path),str(self.workspace.root),None)
        try:check(history.call({'op':'load','sessionId':'shared'})['turns'][0])
        finally:history.close()
        # Older journals saved the latest "running" time in run_end.
        replay={'sequence':0,'turn':{}}
        for frame in [tool('a','running',started=1000),tool('a','running',started=1050),
                      tool('a','succeeded',started=1070,ended=1120),
                      {'kind':'run_end','turn':{'tools':[tool('a','succeeded',started=1070,ended=1120)]}}]:
            self.owner._project(replay,frame)
        self.assertEqual(replay['turn']['tools'][0]['started'],1000)
        self.owner.close()
        reopened=Runs(self.server,self.path)
        try:check(reopened.snapshot()['runs'][0])
        finally:reopened.close()

    def test_project_pi_native_compaction_and_skip(self):
        from runs import compaction_marker
        def marker(kind, **data):
            return compaction_marker({'kind':'native','executor':'pi','event':dict(type=kind, **data)})
        self.assertEqual(marker('compaction_start',reason='manual'),
                         {'type':'compact','origin':'manual','status':'running'})
        self.assertEqual(marker('compaction_end',reason='manual',errorMessage='Nothing to compact')['status'],'noop')
        self.assertEqual(marker('compaction_end',errorMessage='network failure')['status'],'failed')
        self.assertEqual(marker('compaction_end',errorMessage='Nothing to compact',aborted=True)['status'],'cancelled')
        self.assertEqual(marker('compaction_end',result={'tokensBefore':1024})['tokensBefore'],1024)

    def test_snapshot_isolates_parallel_questions_and_pause_state_by_session(self):
        with self.owner.lock:
            for sid in ('work-a','work-b'):
                self.owner.rows[sid]={'sessionId':sid, 'done':False, 'turn':{'id':sid,'started':1},
                    'sequence':1,'frames':[{'kind':'approval','requestId':sid,'id':'same'},
                       {'kind':'question','requestId':sid,'id':'a'},
                       {'kind':'question','requestId':sid,'id':'b'},
                       {'kind':'question_end','requestId':sid,'id':'a'}]}
            self.owner.paused['work-b']='stopped'
        try:
            a=self.owner.snapshot('work-a')
            self.assertTrue(a['queue']['autoDrain'])
            self.assertEqual([x['requestId'] for x in a['pendingApprovals']],['work-a'])
            self.assertEqual([(x['requestId'],x['id']) for x in a['pendingQuestions']],[('work-a','b')])
            self.assertEqual(len(self.owner.snapshot()['pendingApprovals']),2)
            watch=self.owner.snapshot('work-a',watch=True)
            self.assertEqual([r['sessionId'] for r in watch['runs']],['work-a'])
            self.assertEqual(watch['otherRunning'][0]['sessionId'],'work-b')
            self.assertNotIn('answer',watch['otherRunning'][0])
            self.assertNotIn('tools',watch['otherRunning'][0])
        finally:
            self.owner.rows.clear()

    def test_model_observations_replay_last_context_without_republishing(self):
        from native_usage import context_measurements
        observations=[]
        self.server.native_services=SimpleNamespace(publish_model_observation=lambda *pair:observations.append(pair))
        weights,chars=context_measurements({'system':'hidden','tools':[{'name':'read'}],
                                            'messages':[{'role':'user','content':'private-prompt'}]})
        def call(name,tokens,state='completed'):
            return {'kind':'usage','scope':'model-call','source':'model-relay','callId':name,'callState':state,
                    'durationMs':123,'measuredAt':500,'contextWindow':1024,'contextWeights':weights,'contextChars':chars,
                    'usage':{'prompt_tokens':tokens,'completion_tokens':3,'cached_tokens':2}}
        self.start('observe',iter([call('a',10),call('b',9),call('c',0,'failed'),
                                   {'kind':'text','text':'done'},{'kind':'done'}]))
        deltas=[frame['modelCall'] for frame in self.owner.events('observe') if frame.get('kind')=='usage']
        self.assertEqual([entry['callId'] for entry in deltas],['a','b','c'])
        self.assertEqual(self.owner.snapshot()['runs'][0]['modelCalls'],deltas)
        self.assertNotIn('private-prompt',json.dumps(deltas))
        self.assertEqual(len(observations),3)
        first,second,failed=observations
        self.assertLess(first[1]['revision'],second[1]['revision'])
        self.assertEqual(second[1]['providerContextTokens'],12)
        self.assertEqual(second[1]['freeTokens'],1012)
        self.assertEqual(second[0]['cacheReadTokens'],2)
        self.assertEqual(second[1]['categories'][0]['chars'],6)
        self.assertNotIn('private-prompt',json.dumps(observations))
        self.assertIsNone(failed[1])
        self.owner.close()
        recovered=Runs(self.server,self.path)
        try:
            self.assertEqual(recovered.rows['observe']['composition'],second[1])
            self.assertEqual(recovered.rows['observe']['turn']['modelCalls'],deltas)
            self.assertEqual(len(observations),3)
        finally:recovered.close()

    def test_native_tool_and_command_terminals_persist_without_invented_answer(self):
        for name, frames in (('tools-only', [
            {'kind':'tool','id':'native-proof','name':'native_fixture_tool','state':'succeeded','result':'fixture completion'},
            {'kind':'done'}]), ('native-command', [{'kind':'done'}])):
            with self.subTest(name=name):
                self.start(name, iter(frames), session=name)
                completed=list(self.owner.events(name))
                self.assertEqual(self.owner.rows[name]['turn']['state'],'completedSuccess',completed)
                self.assertTrue(any(frame['kind']=='done' for frame in completed),completed)
                self.owner.publish_background(name, {'kind':'background','active':False,'count':0,'scope':'actor'})
                history=History(str(self.path),str(self.workspace.root),None)
                try:
                    stored=history.call({'op':'load','sessionId':name})['turns']
                    self.assertEqual(len(stored),1)
                    self.assertEqual(stored[0]['answer'],'')
                    self.assertEqual(stored[0]['state'],'completedSuccess')
                finally:history.close()

    def test_usage_updates_sum_calls_without_double_counting_sdk_aggregate(self):
        frames = [
            {'kind':'usage','scope':'model-call','source':'model-relay','callId':'first','usage':{'prompt_tokens':10}},
            {'kind':'usage','scope':'model-call','source':'model-relay','callId':'first','callState':'completed',
             'usage':{'prompt_tokens':15,'completion_tokens':3,'total_tokens':18}},
            {'kind':'usage','scope':'model-call','callId':'sdk-copy','usage':{'prompt_tokens':15,'completion_tokens':3,'total_tokens':18}},
            {'kind':'usage','scope':'model-call','source':'model-relay','callId':'second','callState':'completed',
             'usage':{'prompt_tokens':20,'completion_tokens':4,'total_tokens':24}},
            {'kind':'usage','scope':'turn','usage':{'prompt_tokens':35,'completion_tokens':7,'total_tokens':42}},
            {'kind':'text','text':'two native calls'}, {'kind':'done'}]
        self.start('usage', iter(frames)); list(self.owner.events('usage'))
        def check():
            turn=self.owner.snapshot()['runs'][0]
            self.assertEqual(turn['usage'], {'prompt_tokens':35,'completion_tokens':7,'total_tokens':42,
                'modelRequestCount':2,'modelErrorCount':0,'last_prompt_tokens':20,'last_completion_tokens':4})
            self.assertEqual(turn['usageDiagnostics']['source'],'model-relay')
            self.assertIn('reasoning_tokens',turn['usageDiagnostics']['incompleteCounters'])
        check()
        self.owner.close();self.owner=Runs(self.server,self.path)
        try:check()
        finally:self.owner.close()

    def test_journal_turn_facts_merge_over_observed_calls(self):
        # DSH 结算帧：journal 步数与模型/工具耗时进入 turn.usage；token 计数仍以
        # 观测到的 HTTP 调用为准（聚合帧里的 999/9 不得覆盖 35/7）。
        frames = [
            {'kind':'usage','scope':'model-call','source':'model-relay','callId':'first','callState':'completed',
             'usage':{'prompt_tokens':15,'completion_tokens':3,'total_tokens':18}},
            {'kind':'usage','scope':'model-call','source':'model-relay','callId':'second','callState':'completed',
             'usage':{'prompt_tokens':20,'completion_tokens':4,'total_tokens':24}},
            {'kind':'usage','scope':'turn','usage':{'model_steps':2,'total_time':3.5,'tool_duration':1.25,
             'time_to_first_token':0.4,'ttft_steps':2,'last_prompt_tokens':20,'last_completion_tokens':4,
             'prompt_tokens':999,'completion_tokens':9}},
            {'kind':'text','text':'settled'}, {'kind':'done'}]
        self.start('facts', iter(frames)); list(self.owner.events('facts'))
        def check():
            usage=self.owner.snapshot()['runs'][0]['usage']
            self.assertEqual((usage['prompt_tokens'],usage['completion_tokens'],usage['total_tokens']),(35,7,42))
            self.assertEqual(usage['modelRequestCount'],2)
            self.assertEqual(usage['model_steps'],2)
            self.assertEqual(usage['total_time'],3.5)
            self.assertEqual(usage['tool_duration'],1.25)
            self.assertEqual(usage['time_to_first_token'],0.4)
            self.assertEqual(usage['ttft_steps'],2)
            self.assertEqual(usage['last_prompt_tokens'],20)
            self.assertEqual(usage['last_completion_tokens'],4)
        check()
        # 事实随 turn 持久化：重开运行库后仍在。
        self.owner.close();self.owner=Runs(self.server,self.path)
        try:check()
        finally:self.owner.close()

    def test_turn_scoped_budget_frame_is_settled_usage_without_calls(self):
        # oMLX/agents 路径：无 relay 观测时，scope 'turn' 的预算快照就是本轮用量。
        frames=[{'kind':'usage','scope':'turn','usage':{'model_steps':2,'tool_duration':0.5,
                 'prompt_tokens':50,'completion_tokens':10,'total_tokens':60}},
                {'kind':'done'}]
        self.start('budget', iter(frames)); list(self.owner.events('budget'))
        usage=self.owner.snapshot()['runs'][0]['usage']
        self.assertEqual(usage['model_steps'],2)
        self.assertEqual(usage['tool_duration'],0.5)
        self.assertEqual((usage['prompt_tokens'],usage['completion_tokens'],usage['total_tokens']),(50,10,60))

    def test_original_native_cancel_terminal_marks_interrupted(self):
        active=self.start('native-cancel',iter([{'kind':'done','cancelled':True}]))
        list(self.owner.events('native-cancel'))
        self.assertFalse(active.cancelled.is_set())
        self.assertEqual(self.owner.snapshot()['runs'][0]['state'],'completedInterrupted')

    def test_detach_does_not_cancel_and_replay_is_exclusive(self):
        release=threading.Event();self.addCleanup(release.set)
        def native():
            yield {'kind':'text','text':'first'}
            release.wait(5)
            yield {'kind':'text','text':' second'}
            yield {'kind':'done'}
        active=self.start('detach',native())
        attached=self.owner.events('detach')
        first=next(frame for frame in attached if frame['kind']=='text');attached.close()
        self.assertFalse(active.cancelled.is_set())
        with self.assertRaises(ModelError):self.start('conflict',iter([]))
        release.set()
        replay=list(self.owner.events('detach',first['sequence']))
        self.assertTrue(all(frame['sequence']>first['sequence'] for frame in replay if frame['kind']!='heartbeat'))
        self.assertEqual([f['text'] for f in replay if f['kind']=='text'],[' second'])
        self.assertEqual(self.owner.snapshot()['runs'][0]['answer'],'first second')
        self.assertEqual(self.owner.snapshot()['runs'][0]['state'],'completedSuccess')
        history=History(str(self.path),self.workspace.root,None)
        try:self.assertEqual(history.call({'op':'load','sessionId':'shared'})['turns'][0]['answer'],'first second')
        finally:history.close()
        self.assertTrue(self.owner.close())
        self.owner=Runs(self.server,self.path)
        self.assertEqual(self.owner.snapshot()['runs'][0]['answer'],'first second')
        repeated=[]
        def repeat():
            repeated.append(True)
            yield {'kind':'done'}
        with self.assertRaises(ModelError):self.start('detach',repeat())
        self.assertEqual(repeated,[],'a persisted request must never execute again after restart')
        self.owner.close()

    def test_explicit_cancel_pending_interaction_and_owner_lease(self):
        def native():
            yield {'kind':'question','id':'native-option','requestId':'cancel','questions':[{'id':'q','question':'synthetic'}]}
            while not active.cancelled.wait(.01):pass
            yield {'kind':'error','message':'cancelled'}
        active=ActiveRequest();active.executor='pi'
        self.owner.start('cancel','approval',active,{'model':'fixture','messages':[{'role':'user','content':'synthetic'}]},native(),'oMLX','chat')
        subscriber=self.owner.events('cancel')
        next(frame for frame in subscriber if frame['kind']=='question');subscriber.close()
        self.assertEqual(self.owner.snapshot()['pendingQuestions'][0]['id'],'native-option')
        with self.assertRaises(ModelError):Runs(self.server,self.path)
        self.owner.cancel('cancel');list(self.owner.events('cancel'))
        self.assertTrue(active.cancelled.is_set())
        self.assertEqual(self.owner.snapshot()['runs'][0]['state'],'completedInterrupted')
        self.assertEqual(self.owner.snapshot()['pendingQuestions'],[])

    def test_interrupted_durable_run_is_reconciled_without_reexecution(self):
        initial={'id':'interrupted','text':'synthetic interrupted task','answer':'','reasoning':'','model':'fixture','started':1,'state':'running'}
        self.owner._call('open',workspace=self.workspace.root,guiSessionId='old-session',requestId='interrupted',executor='pi',
                         model={'id':'fixture','provider':'oMLX'},task='chat',turn=initial)
        self.owner.close()
        self.owner=Runs(self.server,self.path)
        try:
            record=self.owner.snapshot()['runs'][0]
            self.assertEqual(record['state'],'completedInterrupted')
            self.assertIn('没有自动重发',record['error'])
        finally:self.owner.close()

    def test_terminal_history_and_frames_roll_back_as_one_transaction(self):
        initial={'id':'atomic','text':'synthetic task','answer':'','reasoning':'','model':'fixture','started':2,'state':'running'}
        job=self.owner._call('open',workspace=self.workspace.root,guiSessionId='atomic-session',requestId='atomic',executor='pi',
                             model={'id':'fixture','provider':'oMLX'},task='chat',turn=initial)
        invalid={**initial,'answer':'result','ended':4,'firstToken':1,'state':'completedSuccess'}
        with self.assertRaises(ModelError):self.owner._call('settle',jobId=job['jobId'],state='completed',turn=invalid)
        stored=self.owner._call('list',workspace=self.workspace.root)[0]
        self.assertEqual(stored['job']['state'],'running')
        self.assertEqual(stored['frames'],[])

    def test_native_background_events_update_settled_history_without_new_turn(self):
        self.start('background',iter([{'kind':'tool','id':'shell','name':'native-shell','summary':'native-shell','started':1,'state':'running'},
                                      {'kind':'text','text':'server started'},{'kind':'done'}]))
        list(self.owner.events('background'))
        self.owner.publish_background('background',{'kind':'background','active':True,'count':1})
        self.assertTrue(self.owner.has_active('shared'))
        before=self.owner.snapshot()
        with patch.object(self.owner,'_call',side_effect=ModelError(503,'worker_unavailable','synthetic storage failure')):
            with self.assertRaises(ModelError):
                self.owner.publish_background('background',{'kind':'text','text':'must not project uncommitted text'})
        self.assertEqual(self.owner.snapshot(),before)
        self.owner.publish_background('background',{'kind':'tool','id':'shell','name':'native-shell','state':'succeeded','ended':2,'result':'native exit'})
        self.owner.publish_background('background',{'kind':'background','active':False,'count':0})
        history=History(str(self.path),self.workspace.root,None)
        try:
            saved=history.call({'op':'load','sessionId':'shared'})['turns']
            self.assertEqual(len(saved),1)
            self.assertEqual(saved[0]['tools'][0]['state'],'succeeded')
            self.assertFalse(saved[0]['backgroundActive'])
        finally:history.close()

    def test_native_tools_only_terminal_is_success(self):
        self.start('tools-only',iter([{'kind':'tool','id':'shell','name':'native-shell','state':'succeeded'}, {'kind':'done'}]))
        list(self.owner.events('tools-only'))
        self.assertEqual(self.owner.snapshot()['runs'][0]['state'],'completedSuccess')

    def test_http_subscriber_disconnect_keeps_same_server_run(self):
        origin='http://127.0.0.1:5188'
        bridge=OmlxBridge(8000,'','','')
        bridge.models=lambda:[{'id':'fixture','provider':'oMLX','loaded':True,'loading':False,'efforts':[],'service':'omlx'}]
        bridge._headers=lambda *_:{'Content-Type':'application/json'}
        server=Server(0,self.workspace,origin,omlx=bridge,title_provider=lambda _:None)
        server.data_root=self.root/'native-profile'
        server.history=History(str(self.root/'http.sqlite'),self.workspace.root,None)
        release=threading.Event()
        def native(*_):
            yield {'kind':'text','text':'desktop'}
            release.wait(5)
            yield {'kind':'text','text':' and phone'}
            yield {'kind':'done'}
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        def post(action,payload):
            conn=http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=10)
            conn.request('POST','/v1/natsum/'+action,json.dumps(payload),{'Origin':origin,'Content-Type':'application/json'})
            return conn,conn.getresponse()
        try:
            with patch('service.dispatch',native):
                conn,response=post('chat',{'requestId':'http-owned','model':'fixture','messages':[{'role':'user','content':'synthetic'}]})
                self.assertEqual(response.status,200)
                self.assertEqual(response.getheader('X-Natsum-Run-Owner'),'server')
                while json.loads(response.readline())['kind']!='text':pass
                response.close();conn.close()
                conn,response=post('runs',{'op':'snapshot'})
                snapshot=json.load(response)['value'];conn.close()
                self.assertEqual(snapshot['runs'][0]['id'],'http-owned')
                self.assertEqual(snapshot['runs'][0]['state'],'running')
                release.set()
                conn,response=post('runs',{'op':'events','requestId':'http-owned','after':0})
                frames=[json.loads(line) for line in response.read().splitlines()];conn.close()
                self.assertEqual([f['text'] for f in frames if f['kind']=='text'],['desktop',' and phone'])
                self.assertEqual(frames[-1]['kind'],'done')
        finally:
            release.set();server.shutdown();server.server_close();thread.join()
            if server.runs:server.runs.close()
            server.history.close()


class QueueDeliveryTest(unittest.TestCase):
    """会话消息排队：入队、FIFO 自动派发、取消/stop 暂停、立即发送、撤回与排序。

    begin_chat 被替换为受控替身：每条派发的消息变成一条可手动收口的运行记录，
    队列机制（而非聊天管线）是这里的被测对象。"""
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='natsum-queue-')
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);work=self.root/'workspace';work.mkdir()
        self.workspace=Workspace(str(work));self.addCleanup(self.workspace.close)
        self.server=SimpleNamespace(workspace=self.workspace,omlx=SimpleNamespace(finish=lambda *_:None),
            data_root=None,titles=None,modes=SimpleNamespace(change=lambda params:{'revision':0,'sessionId':params['sessionId']}))
        self.path=self.root/'history.sqlite'
        self.owner=Runs(self.server,self.path);self.addCleanup(self.owner.close)
        self.actives={};self.dispatched=[];self.releases={};self.route_text={}
        def fake_begin_chat(server,params,scoped,account_token=None,*,queue_config=None):
            self.route_text[params["requestId"]]=(queue_config or {}).get("routingText")
            request_id=params['requestId'];session_id=params['sessionId']
            self.dispatched.append(request_id)
            active=ActiveRequest();active.executor='pi'
            self.actives[request_id]=active
            release=self.releases.setdefault(request_id,threading.Event())
            def native():
                yield {'kind':'text','text':'queued answer'}
                while not release.is_set():
                    if active.cancelled.is_set():break
                    release.wait(0.05)
                yield {'kind':'done','cancelled':active.cancelled.is_set()}
            self.owner.start(request_id,session_id,active,
                {'model':params.get('model') or 'fixture','messages':params.get('messages') or [{'role':'user','content':'queued'}]},
                native(),'oMLX',params.get('task','chat'),client_turn=params.get('clientTurn'))
            return {'owned':True,'requestId':request_id,'executor':'pi','task':params.get('task','chat')}
        patcher=patch('service.begin_chat',fake_begin_chat);patcher.start();self.addCleanup(patcher.stop)

    # ── helpers ──────────────────────────────────────────────────────────────
    def start_run(self,request_id,session='s'):
        active=ActiveRequest();active.executor='pi';self.actives[request_id]=active
        release=self.releases.setdefault(request_id,threading.Event())
        def native():
            yield {'kind':'text','text':'running'}
            while not release.is_set():
                if active.cancelled.is_set():break
                release.wait(0.05)
            yield {'kind':'done','cancelled':active.cancelled.is_set()}
        self.owner.start(request_id,session,active,{'model':'fixture','messages':[{'role':'user','content':'first'}]},native(),'oMLX','chat')

    def wait_state(self,request_id,state,timeout=10):
        deadline=time.time()+timeout
        while time.time()<deadline:
            row=next((row for row in self.owner.snapshot()['runs'] if row['id']==request_id),None)
            if row is not None and row['state']==state:return row
            time.sleep(0.02)
        self.fail('timeout waiting for run %s state %s'%(request_id,state))

    def queued_ids(self,session='s'):
        return [item['sourceCommandId'] for item in self.owner.queue_state(session)['items']]

    def wait_queued(self,expected,session='s',timeout=10):
        deadline=time.time()+timeout
        while time.time()<deadline:
            if self.queued_ids(session)==expected:return
            time.sleep(0.02)
        self.fail('timeout waiting for queue %s (got %s)'%(expected,self.queued_ids(session)))

    def enqueue(self,request_id,text,session='s',**extra):
        return self.owner.enqueue(session,{'requestId':request_id,'text':text,'model':'fixture',**extra})

    # ── tests ────────────────────────────────────────────────────────────────
    def test_recovered_queue_requires_same_owner_and_never_stores_credentials(self):
        secret='private-in-memory-test-value'
        account=SimpleNamespace(_get=lambda token: {'origin':'https://site.example','user':{'id':2 if token=='different' else 1}} if token else None)
        self.server.deeksuck=account
        self.owner.paused['s']='stopped'
        item={'requestId':'q1','text':'queued','model':'fixture','provider':'DeekSuck'}
        self.owner.enqueue('s',item,account_token=secret)
        saved=self.owner._call('readQueue',workspace=self.owner.workspace)
        self.assertEqual(len(saved),1)
        self.assertNotIn(secret,json.dumps(saved))
        self.assertNotIn('principal',self.owner.queue_state()['items'][0])
        self.assertTrue(self.owner.close())
        self.owner=Runs(self.server,self.path);self.addCleanup(self.owner.close)
        self.assertFalse(self.owner.queue_state('s')['autoDrain'])
        self.assertEqual(self.queued_ids(),['q1'])
        with self.assertRaises(ModelError):self.owner.resume('s',account_token='different')
        self.assertEqual(self.dispatched,[])
        self.releases['q1']=threading.Event()
        self.releases['q1'].set()
        self.owner.resume('s',account_token='renewed')
        self.wait_state('q1','completedSuccess')
        self.assertEqual(self.dispatched,['q1'])
        self.assertEqual(self.owner._call('readQueue',workspace=self.owner.workspace),[])

    def test_v4_queue_is_session_scoped_and_stale_drag_is_non_destructive(self):
        self.owner.queue_command('s','setAutoDrain',{'autoDrain':False})
        self.enqueue('one','first')
        self.enqueue('two','second')
        before=self.owner.conversation_queue('s')
        self.assertNotIn('sessionId',before['items'][0])
        key=before['items'][0]['queueItemId']
        with self.assertRaises(ModelError):
            self.owner.queue_command('other','deleteQueueItem',{'queueItemId':key})
        with self.assertRaises(ModelError):
            self.owner.queue_command('s','reorderQueueItem',{'queueItemId':key,'beforeQueueItemId':'missing'})
        self.assertEqual(before,self.owner.conversation_queue('s'))
        self.owner.queue_command('s','reorderQueueItem',{'queueItemId':key,'beforeQueueItemId':None})
        self.assertEqual(self.queued_ids(),['two','one'])
        self.owner.queue_command('s','deleteQueueItem',{'queueItemId':key})
        self.assertEqual(self.queued_ids(),['two'])

    def test_busy_enqueue_queues_wire_fields_and_drains_fifo(self):
        self.start_run('r3')
        self.enqueue('r5','fifth',textAttachments=[{'ref':'att-1','fileName':'note.txt','mime':'text/plain','bytes':4,'text':'note','dataBase64':'bm90ZQ=='}])
        self.enqueue('r7','seventh')
        state=self.owner.queue_state('s')
        self.assertTrue(state['autoDrain']);self.assertNotIn('pauseReason',state)
        item=state['items'][0]
        self.assertEqual(item['sourceCommandId'],'r5');self.assertEqual(item['clientId'],'natsum')
        self.assertEqual(item['kind'],'sendText');self.assertEqual(item['delivery'],{'requested':'queue','admitted':'queue'})
        self.assertEqual(item['steer'],{'state':'notRequested'});self.assertEqual(item['dispatch'],{'state':'queued'})
        self.assertEqual(item['order']['queuePosition'],0);self.assertEqual(item['sessionId'],'s')
        # 原生 AttachmentRef 投影：引用与展示元信息在 wire，内容本体不在。
        self.assertEqual(item['attachments'][0],{'ref':'att-1','fileName':'note.txt','mime':'text/plain','bytes':4})
        self.assertEqual(self.queued_ids(),['r5','r7'])
        self.assertEqual(self.dispatched,[])  # busy → nothing dispatched yet
        # r3 settles → autoDrain dispatches r5 only; r7 waits for r5.
        self.releases['r3'].set()
        self.wait_state('r3','completedSuccess')
        self.wait_state('r5','running')
        self.wait_queued(['r7'])
        self.releases['r5'].set()
        self.wait_state('r5','completedSuccess')
        self.wait_state('r7','running')
        self.releases['r7'].set()
        self.wait_state('r7','completedSuccess')
        self.assertEqual(self.queued_ids(),[])
        self.assertEqual(self.dispatched,['r5','r7'])
        self.assertEqual(self.route_text, {'r5':'fifth','r7':None})

    def test_cancel_active_run_pauses_queue_until_resume(self):
        self.start_run('r3')
        self.enqueue('r5','fifth');self.enqueue('r7','seventh')
        self.owner.cancel('r3')
        self.wait_state('r3','completedInterrupted')
        # 原生 stop 语义：autoDrain=false、pauseReason=stopped，排队消息保留等待用户。
        state=self.owner.queue_state('s')
        self.assertFalse(state['autoDrain']);self.assertEqual(state['pauseReason'],'stopped')
        self.assertEqual(self.queued_ids(),['r5','r7'])
        self.assertEqual(self.dispatched,[])
        self.owner.resume('s')
        self.wait_state('r5','running')
        self.wait_queued(['r7'])
        self.assertTrue(self.owner.queue_state('s')['autoDrain'])
        self.releases['r5'].set();self.wait_state('r5','completedSuccess')
        self.wait_state('r7','running')
        self.releases['r7'].set();self.wait_state('r7','completedSuccess')

    def test_send_now_jumps_queue_stops_current_and_rearms(self):
        self.start_run('r3')
        self.enqueue('r5','fifth');self.enqueue('r7','seventh')
        items=self.owner.queue_state('s')['items']
        self.owner.send_now(items[1]['queueItemId'])  # r7 → 立即发送
        self.wait_state('r3','completedInterrupted')
        self.wait_state('r7','running')
        # r7 越过 r5 先跑；成功派发清除了 stop 暂停，r5 之后自动续跑。
        self.wait_queued(['r5'])
        self.assertTrue(self.owner.queue_state('s')['autoDrain'])
        self.releases['r7'].set()
        self.wait_state('r7','completedSuccess')
        self.wait_state('r5','running')
        self.releases['r5'].set()
        self.wait_state('r5','completedSuccess')

    def test_dequeue_reorder_validation_and_dispatched_404(self):
        self.start_run('r3')
        self.enqueue('r5','fifth');self.enqueue('r7','seventh')
        items=self.owner.queue_state('s')['items']
        with self.assertRaises(ModelError):self.enqueue('r5','again')            # duplicate requestId
        with self.assertRaises(ModelError):self.owner.enqueue('s',{'requestId':'r9','text':'no model'})
        with self.assertRaises(ModelError):self.owner.enqueue('s',{'requestId':'r9','model':'fixture'})  # no content
        state=self.owner.reorder(items[1]['queueItemId'],items[0]['queueItemId'])
        self.assertEqual([item['sourceCommandId'] for item in state['items']],['r7','r5'])
        self.assertEqual([item['order']['queuePosition'] for item in state['items']],[0,1])
        state=self.owner.dequeue(items[1]['queueItemId'])  # drop r7
        self.assertEqual([item['sourceCommandId'] for item in state['items']],['r5'])
        with self.assertRaises(ModelError):self.owner.dequeue('missing')
        self.releases['r3'].set()
        self.wait_state('r3','completedSuccess')
        self.wait_state('r5','running')
        with self.assertRaises(ModelError):self.owner.dequeue(items[0]['queueItemId'])  # r5 already dispatched

    def test_idle_enqueue_dispatches_immediately_and_second_queues(self):
        self.enqueue('r1','first')
        self.wait_state('r1','running')
        self.assertEqual(self.queued_ids(),[])  # startNow semantics while idle
        self.enqueue('r2','second')
        self.wait_queued(['r2'])
        self.releases['r1'].set()
        self.wait_state('r1','completedSuccess')
        self.wait_state('r2','running')
        self.releases['r2'].set()
        self.wait_state('r2','completedSuccess')

    def test_dispatch_failure_pauses_queue_with_error_and_retry_on_resume(self):
        original=patch.object(self.owner,'_dispatch',side_effect=ModelError(503,'backend_unavailable','synthetic outage'))
        original.start();self.addCleanup(original.stop)
        self.enqueue('r5','fifth')  # idle → 入队即派发 → 合成失败
        state=self.owner.queue_state('s')
        self.assertFalse(state['autoDrain']);self.assertEqual(state['pauseReason'],'error')
        self.assertEqual(self.queued_ids(),['r5'])
        self.assertEqual(state['items'][0]['dispatch'],{'state':'queued'})
        original.stop()
        self.owner.resume('s')
        self.wait_state('r5','running')
        self.assertTrue(self.owner.queue_state('s')['autoDrain'])
        self.releases['r5'].set()
        self.wait_state('r5','completedSuccess')
