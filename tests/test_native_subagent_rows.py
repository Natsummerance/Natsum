"""Parent-scoped Gloom child rows from real resident CLIs in temporary homes."""
import json
from pathlib import Path
import runpy
import sqlite3
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

import test_queue_v4_delivery as fixture
from native_projection import NativeProjection
from native_subagent_rows import child_rows
from runs import Runs


class ChildRows(unittest.TestCase):
    def exercise(self,kernel,*,fast=False):
        case=fixture.Delivery('test_'+kernel)
        case.setUp()
        self.addCleanup(case.doCleanups)
        case.kernel=kernel
        sid,server=case.sid,case.server
        server.modes.change(dict(op='permission',sessionId=sid,value='danger-full-access'))
        path=case.work/'sample.txt'
        path.write_text('fixture 37')
        task='Read fixture facts and summarize. SAMPLE-CHILD-QUESTION'
        name,args={
            'loop':('subagent',dict(task=task)),
            'opencode':('subagent',dict(agent='general',description='fixture-task',prompt=task)),
            'codex':('spawn_agent',dict(message=task)),
            'claude':('Agent',dict(description='fixture-task',prompt=task,subagent_type='general-purpose',
                                   run_in_background=not fast)),
        }[kernel]
        started=threading.Event()
        notified=threading.Event()
        self.addCleanup(case.release.set)
        def messages(body):
            return str(body.get('messages',body.get('input',[])))
        def choose(body):
            if not body.get('tools'):return
            if not started.is_set():
                started.set()
                if kernel=='codex':
                    ns=next(row for row in body['tools'] if row.get('name')=='multi_agent_v1')
                    self.assertIn(name,[t.get('name') for t in ns['tools']])
                    return name,args,ns['name']
                self.assertIn(name,[t.get('function',t).get('name') for t in body['tools']])
                return name,args,None
            if 'call_fixture_1' not in messages(body) and not case.entered.is_set():
                case.entered.set()
                if not fast:self.assertTrue(case.release.wait(28))
                if kernel=='codex':return 'exec_command',dict(cmd='cat sample.txt'),None
                if kernel=='claude':return 'Read',dict(file_path=str(path)),None
                return 'read',dict(path=str(path)),None
        def answer(body):
            m=messages(body)
            if '<task-notification>' in m and '<result>CHILD-ANSWER</result>' in m:notified.set()
            return 'CHILD-ANSWER' if task in m and 'call_fixture_1' not in m else 'PARENT-ANSWER'
        case.model.tool_selector=choose
        case.model.response_for=answer
        case.accept('main','startNow',text='PARENT-ONLY')
        self.assertTrue(case.entered.wait(18))
        root=dict(workspacePath=str(case.work),sessionId=sid)
        def index():return case.rpc('agent','listSessionSubagents',root)
        def read(target,**kw):return case.rpc('agent','conversationRowsRangeV4',{**target,**kw})
        if not fast:
            deadline=time.monotonic()+8
            while not (running:=index()['running']) and time.monotonic()<deadline:time.sleep(.05)
            self.assertEqual(len(running),1)
            child=running[0]['childSessionId']
            view=read({**root,'parentSessionId':sid,'sessionId':child})
            self.assertEqual([r['text'] for r in view['rows'] if r['kind']=='userInput'],[task])
            self.assertEqual(view['rows'][0]['state'],'running')
            case.release.set()
        case.wait('main')
        with server.runs.lock:
            self.assertTrue(server.runs.lock.wait_for(lambda:all(r['done'] and not r.get('background_active')
                                                               for r in server.runs.rows.values()),timeout=20))
        if kernel=='claude' and not fast:
            # The CLI reports task_notification, then automatically submits
            # its result to the parent. Wait for that native request before
            # counting requests made by the read-only inspection path.
            self.assertTrue(notified.wait(8))
        info=index()
        self.assertEqual(info['running'],[])
        entry,=info['ended']['items']
        self.assertNotEqual(entry['toolCallId'],entry['childSessionId'])
        if not fast:self.assertEqual(entry['childSessionId'],child)
        with server.runs.lock:
            launches=[f for r in server.runs.rows.values() for f in r['frames']
                      if f.get('kind')=='tool' and f.get('id')==entry['toolCallId']]
        self.assertTrue(launches)
        self.assertEqual(launches[0]['state'],'running')
        self.assertTrue(all(f.get('started')==launches[0]['started'] for f in launches))
        self.assertEqual(entry['startedAt'],launches[0]['started'])
        if kernel=='claude':
            with server.runs.lock:
                reads=[f for row in server.runs.rows.values() for f in row['frames']
                       if f['kind']=='tool' and f['name']=='Read']
            self.assertEqual([f['state'] for f in reads],['running','succeeded'])
            for tool in reads:
                self.assertEqual(tool['parentToolUseId'],entry['toolCallId'])
                self.assertEqual(tool['parentAgentId'],entry['childSessionId'])
            # Reuse the CLI's actual child identities to test each ownership
            # marker independently. Neither can change the parent's plan.
            modes=SimpleNamespace(change=lambda *_a,**_kw:self.fail('child changed parent plan'))
            runs=SimpleNamespace(server=SimpleNamespace(modes=modes))
            active=SimpleNamespace(executor='claude',plan_revision=9)
            parent={'sessionId':sid,'active':active}
            for key,raw in (('parentAgentId','agent_id'),('parentToolUseId','parent_tool_use_id')):
                owner=reads[-1][key]
                Runs._sync_plan(runs,parent,{'kind':'tool','name':'ExitPlanMode','state':'succeeded',key:owner})
                Runs._sync_plan(runs,parent,{'kind':'native','event':{'type':'system','subtype':'status',
                                'permissionMode':'default',raw:owner}})
            self.assertEqual(active.plan_revision,9)
        target={**root,'parentSessionId':sid,'sessionId':entry['childSessionId']}
        actors=set(server.native_actors.actors)
        calls=len(case.model.calls)
        result=read(target)
        rows=result['rows']
        self.assertEqual([r['kind'] for r in rows],['turnHeader','userInput','toolCall','assistantText'])
        self.assertEqual(rows[0]['state'],'completedSuccess')
        self.assertEqual(rows[1]['text'],task)
        self.assertEqual(rows[2]['status'],'success')
        self.assertIn('fixture 37',rows[2]['output']['text'])
        self.assertEqual(rows[3]['text'],'CHILD-ANSWER')
        self.assertNotIn('PARENT-',json.dumps(rows))
        tail=read(target,limit=2)
        self.assertTrue(tail['hasMore'])
        head=read(target,limit=2,beforeRowId=tail['rows'][0]['rowId'])
        self.assertFalse(head['hasMore'])
        self.assertEqual(head['rows']+tail['rows'],rows)
        # Reopen the committed ledger without ever creating an actor or the
        # run owner. A copied parent card alone does not authorize the child.
        cold=NativeProjection(SimpleNamespace(workspace=server.workspace,history=server.history))
        self.assertEqual(child_rows(cold,target,kernel,result['atLogEpoch']),result)
        with server.runs.lock:
            self.assertEqual({row['sessionId'] for row in server.runs.rows.values()},{sid})
        first=server.history.call(dict(op='load',sessionId=sid))['turns'][0]
        server.history.call(dict(op='append',sessionId='other',expectedTurnCount=0,
                                 turn={**first,'id':'other-turn'}))
        for executor,edit in ((kernel,dict(parentSessionId='other')),(kernel,dict(sessionId=entry['toolCallId'])),
                              ('codex' if kernel!='codex' else 'loop',{})):
            denied=case.call('agent','conversationRowsRangeV4',{**target,**edit},executor=executor,status=404)
            self.assertEqual(denied['error']['code'],'subagent_not_found')
        self.assertEqual(set(server.native_actors.actors),actors)
        self.assertEqual(len(case.model.calls),calls)

    def test_claude_background(self):self.exercise('claude')
    def test_claude_foreground(self):self.exercise('claude',fast=True)
    def test_codex(self):self.exercise('codex')
    def test_opencode(self):self.exercise('opencode')
    def test_loop(self):self.exercise('loop')
    def test_loop_faster_than_poll(self):self.exercise('loop',fast=True)

    def test_parent_arguments_and_results_do_not_authorize_children(self):
        for kernel in ('claude','codex','opencode','loop'):
            tool=dict(id='tool',name='Agent',executor=kernel,input=dict(childSessionId='agent-forged'),
                      result='agent-forged')
            self.assertIsNone(NativeProjection._subagent_child_id(tool))
            self.assertIsNone(NativeProjection._subagent_child_id({**tool,'childSessionId':'tool'}))
            self.assertEqual(NativeProjection._subagent_child_id({**tool,'childSessionId':'bound'}),'bound')

    def test_loop_nonunique_or_foreign_children(self):
        read=runpy.run_path(str(Path(__file__).resolve().parents[1]/'backend/natsum-loop/main.py'))['child_updates']
        trace=dict(id='call',task='same task',parent='parent',seq=10,generation=1)
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            db=sqlite3.connect(folder/'events.db')
            self.addCleanup(db.close)
            db.execute('CREATE TABLE events(tenant,generation,session_key,session_seq,global_seq,kind,ts_ms,payload)')
            def event(session,seq,kind,**payload):
                db.execute('INSERT INTO events VALUES(?,?,?,?,?,?,?,?)',('local',1,session,seq,seq,kind,1,
                            json.dumps(dict(event=dict(payload=payload)))))
                db.commit()
            event('parent',10,'update',update=dict(type='tool_call',name='subagent',id='call',raw_input=dict(task='same task')))
            event('foreign',11,'session_opened',parent='another-parent')
            event('parent',12,'subagent_started',child='foreign',task='same task',depth=1)
            self.assertIsNone(read(folder,trace.copy()))
            event('a',13,'session_opened',parent='parent')
            event('parent',14,'subagent_started',child='a',task='same task',depth=1)
            self.assertEqual(read(folder,trace.copy()),'a')
            self.assertIsNone(read(folder,{**trace,'id':'other'}))
            self.assertIsNone(read(folder,{**trace,'generation':2}))
            self.assertIsNone(read(folder,{**trace,'ambiguous':True}))
            event('b',15,'session_opened',parent='parent')
            event('parent',16,'subagent_started',child='b',task='same task',depth=1)
            self.assertIsNone(read(folder,trace.copy()))

    def test_plan_directory_does_not_promote_child_exit_to_parent(self):
        # The four spellings belong to a single Gloom card. A second thread
        # may finish its plan in the same event stream without closing ours.
        view=NativeProjection(SimpleNamespace(workspace=SimpleNamespace(root='/session')))
        names=['ExitPlanMode','exit_plan','exit_plan_mode','plan_exit']
        calls=[dict(id='t'+str(i),name=name,state='succeeded',
                    input=json.dumps({'plan':'# keep '+str(i)}) if i==2 else {'plan':'# keep '+str(i)})
               for i,name in enumerate(names)]
        calls.extend(dict(id='sub'+field,name='ExitPlanMode',state='succeeded',
                          input={'plan':'child only'},**{field:'child'})
                     for field in ('childSessionId','parentAgentId','parentToolUseId'))
        turn={'id':'turn','text':'test','state':'completedSuccess','started':1,'ended':2,'tools':calls}
        view._facts=lambda sid: ({'revision':5},{},[turn],[])
        view.native_conversation_view=lambda sid: None
        view._event_seq=lambda sid: 17
        plan=view.conversation_plans('parent','epoch')
        self.assertEqual((plan['atSeq'],plan['atLogEpoch']),(17,'epoch'))
        self.assertEqual([r['toolCallId'] for r in plan['plans']],['t3','t2','t1','t0'])
        self.assertEqual([r['input']['plan'] for r in plan['plans']],['# keep '+str(i) for i in reversed(range(4))])
        self.assertTrue(all(r['toolName']=='ExitPlanMode' for r in plan['plans']))
        self.assertEqual([c['name'] for c in calls[:4]],names)
        self.assertIsInstance(calls[2]['input'],str)

