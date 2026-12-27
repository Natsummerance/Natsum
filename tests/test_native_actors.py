"""Native actor ownership fixtures: no model, network account or user history."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/natsum-service"))
from native_actors import NativeActors, identity
from omlx import ActiveRequest

FIXTURE = r'''
import json, os, subprocess, sys, threading, time
lock=threading.Lock(); current=None; jobs=[]
def emit(value):
 with lock: print(json.dumps(value),flush=True)
def end_job(rid,scope):
 time.sleep(.5)
 emit({'kind':'tool','id':'old-job','state':'completed','result':'background-ok','requestId':rid})
 emit({'kind':'background','active':False,'count':0,'requestId':rid,**scope})
for line in sys.stdin:
 d=json.loads(line)
 if d.get('kind')=='shutdown':
  for job in jobs:job.terminate();job.wait()
  break
 if d.get('kind')=='cancel':
  emit({'kind':'done','requestId':current,'cancelled':True});emit({'kind':'actor_ready'});continue
 current=d['requestId']
 if d['messages'][-1]['content']=='wait-cancel':continue
 if d['messages'][-1]['content'].startswith('start'):
  job=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);jobs.append(job)
  emit({'kind':'tool','id':'old-job','state':'running','requestId':current})
  scope={'scope':'actor'} if d['messages'][-1]['content']=='start-actor' else {}
  emit({'kind':'background','active':True,'count':1,'requestId':current,**scope})
  threading.Thread(target=end_job,args=(current,scope),daemon=True).start()
 if d.get('executor')=='dsh':emit({'kind':'native','executor':'dsh','method':'session.event','params':{'event':{'type':'turn/start'}}})
 emit({'kind':'text','text':json.dumps({'pid':os.getpid(),'job':jobs[0].pid if jobs else None}),'requestId':current})
 emit({'kind':'done','requestId':current});emit({'kind':'actor_ready'})
'''


class FixtureResources:
    def __init__(self, script, profile):
        self.profile = str(profile)
        self.process = subprocess.Popen([sys.executable, str(script)], stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        self.server = SimpleNamespace(actor=None, active=None, payload={}, kernel=None, started=False, issue="", usage={})

    def message(self, request_id, active, payload):
        return {**payload, "requestId": request_id, "executor": active.executor}

    def close(self):
        try: os.killpg(self.process.pid, signal.SIGTERM)
        except ProcessLookupError: pass
        try: self.process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            os.killpg(self.process.pid, signal.SIGKILL); self.process.wait()
        self.process.stdin.close(); self.process.stdout.close()


class ActorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="natsum-actor-fixture-")
        self.root = Path(self.temp.name)
        script = self.root / "fixture.py"; script.write_text(FIXTURE)
        self.background, self.launched, self.finished = [], [], []
        self.owner = SimpleNamespace(runs=SimpleNamespace(publish_background=lambda rid, event: self.background.append((rid, event))))
        def factory(bridge, rid, active, payload, *, actor, profile):
            self.assertTrue(actor)
            resource = FixtureResources(script, profile); self.launched.append(resource)
            return resource
        self.pool = NativeActors(self.owner, factory)
        self.bridge = SimpleNamespace(finish=lambda rid, active: self.finished.append(rid))

    def tearDown(self):
        self.pool.close(); self.temp.cleanup()

    def active(self, account="one", effort="high"):
        value = ActiveRequest(); value.executor = "pi"; value.model_limits = {"context": 100}
        value.runtime_context = {"workspace": str(self.root), "profile": str(self.root / "profile"),
                                 "sessionId": "synthetic-session", "permission": "workspace-write", "preset": "standard"}
        value.service_endpoint = {"url": "http://127.0.0.1:1"}; value.service_headers = {"Authorization": "Bearer " + account}
        return value

    def payload(self, text="next", model="fixture-model", effort="high"):
        return {"model": model, "reasoning_effort": effort, "messages": [{"role": "user", "content": text}]}

    def run_turn(self, rid, text="next", **kwargs):
        active = kwargs.pop("active", self.active())
        events = list(self.pool.stream(self.bridge, rid, active, self.payload(text, **kwargs)))
        self.assertEqual(events[-1]["kind"], "done", events)
        return events

    def test_cold_menu_registration_orders_only_its_own_first_request(self):
        from native_admission import registering
        started = threading.Event()
        finished = threading.Event()
        result = []

        def send():
            started.set()
            result.extend(self.pool.stream(self.bridge, "send", self.active(), self.payload()))
            finished.set()

        with registering(self.owner, "synthetic-session"):
            thread = threading.Thread(target=send, daemon=True)
            thread.start()
            self.assertTrue(started.wait(2))
            other = self.active()
            other.runtime_context["sessionId"] = "unrelated"
            self.run_turn("other", active=other)
            self.assertFalse(finished.wait(.15))
            self.assertEqual(len(self.launched), 1)
            self.run_turn("menu")
        thread.join(5)
        self.assertTrue(finished.is_set())
        self.assertEqual([item['kind'] for item in result], ["text", "done"])
        self.assertEqual(len(self.launched), 2)
        self.assertEqual(self.finished.count("send"), 1)

    def test_change_approval_prompts_restarts_actor_without_switching_storage(self):
        first = self.active()
        first.runtime_context["approvalPrompts"] = False
        self.run_turn("disabled", active=first)
        second = self.active()
        second.runtime_context["approvalPrompts"] = True
        self.run_turn("enabled", active=second)
        self.assertEqual(len(self.launched), 2)
        self.assertEqual(self.launched[0].profile, self.launched[1].profile)
        self.assertIsNotNone(self.launched[0].process.poll())

    def test_background_survives_done_and_second_turn(self):
        first = self.run_turn("first", "start")
        metadata = json.loads(next(x["text"] for x in first if x["kind"] == "text"))
        os.kill(metadata["job"], 0)
        self.assertIsNone(self.launched[0].process.poll())
        second = self.run_turn("second")
        self.assertEqual(json.loads(next(x["text"] for x in second if x["kind"] == "text"))["pid"], metadata["pid"])
        deadline = time.monotonic() + 3
        while not self.background and time.monotonic() < deadline: time.sleep(.02)
        self.assertTrue(any(rid == "first" and frame.get("result") == "background-ok" for rid, frame in self.background), self.background)
        self.assertFalse(any(rid == "second" for rid, frame in self.background))
        self.assertEqual(self.finished, ["first", "second"])

    def test_mutable_config_reuses_native_storage_and_freezes_running_authority(self):
        self.run_turn("a", "start-actor")
        rejected=list(self.pool.stream(self.bridge,'busy-change',self.active(),self.payload(model='other-model')))
        self.assertEqual(rejected[-1]['kind'],'error')
        self.assertEqual(len(self.launched),1)
        self.assertIsNone(self.launched[0].process.poll())
        deadline=time.monotonic()+3
        actor=next(iter(self.pool.actors.values()))
        while (actor.actor_background or {}).get('active') and time.monotonic()<deadline:time.sleep(.02)
        self.run_turn('b',model='other-model')
        self.assertEqual(len(self.launched),2)
        self.assertEqual(self.launched[0].profile,self.launched[1].profile)
        self.assertIsNotNone(self.launched[0].process.poll())
        self.run_turn('c',active=self.active('two'))
        self.assertEqual(len(self.launched),3)
        self.assertNotEqual(self.launched[1].profile,self.launched[2].profile)
        self.assertIsNone(self.launched[1].process.poll())
        self.assertNotIn('Bearer',self.launched[0].profile)
        self.assertNotEqual(identity(self.bridge,self.active('one'),self.payload()),identity(self.bridge,self.active('two'),self.payload()))

    def test_actor_background_zero_clears_every_related_turn(self):
        self.run_turn("first", "start-actor"); self.run_turn("second")
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            cleared = {rid for rid, event in self.background if event.get("kind") == "background" and not event["active"]}
            if cleared == {"first", "second"}: break
            time.sleep(.02)
        self.assertEqual(cleared, {"first", "second"}, self.background)

    def test_idle_background_snapshots_are_deduplicated_but_activity_changes_are_not(self):
        self.run_turn('first')
        actor=next(iter(self.pool.actors.values()))
        event={'kind':'background','scope':'actor','active':False,'count':0}
        for _ in range(50):actor.background_activity(event)
        self.assertEqual(len(self.background),1)
        actor.resources.server.model_active=1
        for _ in range(50):actor.background_activity(event)
        self.assertEqual(len(self.background),2);self.assertTrue(self.background[-1][1]['active'])
        actor.resources.server.model_active=0
        actor.publish('first',{'kind':'question','id':'native-question'})
        actor.background_activity(event)
        self.assertEqual(len(self.background),3)
        actor.publish('first',{'kind':'question_end','id':'native-question'})
        self.assertEqual(len(self.background),5);self.assertFalse(self.background[-1][1]['active'])
        actor.publish('first',{'kind':'tool','id':'native-tool','state':'running'})
        actor.publish('first',{'kind':'tool','id':'native-tool','state':'running'})
        self.assertEqual(len(self.background),7)

    def test_dsh_native_start_locks_preset_across_model_branches(self):
        from omlx import ModelError
        locks = {}
        def check(sid, preset):
            if sid in locks and locks[sid] != preset:
                raise ModelError(409, "native_preset_locked", "new session required")
        def freeze(sid, preset): check(sid, preset); locks.setdefault(sid, preset)
        self.owner.modes = SimpleNamespace(check_preset=check, lock_preset=freeze)
        active = self.active(); active.executor = "dsh"
        self.run_turn("first", active=active)
        self.assertEqual(locks, {"synthetic-session": "standard"})
        other = self.active(); other.executor = "dsh"; other.runtime_context["preset"] = "ptc"
        frames = list(self.pool.stream(self.bridge, "other", other, self.payload(model="new-model")))
        self.assertEqual(frames[-1]["kind"], "error", frames)
        self.assertEqual(len(self.launched), 1)

    def test_cancel_retains_actor_and_accepts_next_turn(self):
        active = self.active(); result = []
        thread = threading.Thread(target=lambda: result.extend(self.pool.stream(self.bridge, "cancel", active, self.payload("wait-cancel"))))
        thread.start()
        deadline = time.monotonic() + 3
        while not self.launched and time.monotonic() < deadline: time.sleep(.01)
        time.sleep(.1); active.cancel(); thread.join(3)
        self.assertFalse(thread.is_alive())
        self.assertTrue(result[-1].get("cancelled"), result)
        self.run_turn("after-cancel")
        self.assertEqual(len(self.launched), 1)

    def test_cancel_before_or_during_cold_launch_never_submits_the_prompt(self):
        active = self.active()
        active.cancel()
        self.assertEqual(self.run_turn('before', active=active), [{'kind':'done', 'cancelled':True}])
        self.assertFalse(self.launched)
        factory = self.pool.factory
        def stop_before_ready(bridge, rid, active, payload, **options):
            resources = factory(bridge, rid, active, payload, **options)
            active.cancel()
            return resources
        self.pool.factory = stop_before_ready
        self.assertEqual(self.run_turn('during'), [{'kind':'done', 'cancelled':True}])
        actor, = self.pool.actors.values()
        self.assertTrue(actor.ready.is_set())
        self.assertFalse(actor.requests)
        self.pool.factory = factory
        self.run_turn('resume')
        self.assertEqual(len(self.launched), 1)
        self.assertEqual(self.finished, ['before', 'during', 'resume'])

    def test_cold_control_waits_for_registration_without_waiting_for_turn_completion(self):
        script = r"""
        import {PassThrough} from 'node:stream';
        import {setImmediate as tick} from 'node:timers/promises';
        import {requests,actorControls,emit,actorReady} from './backend/native-runtime.mjs';
        const pipe=new PassThrough();
        Object.defineProperty(process,'stdin',{value:pipe});
        const rows=requests(), next=rows.next();
        const write=frame=>pipe.write(JSON.stringify(frame)+'\n');
        const menu=id=>write({kind:'native_request',id,method:'commands/list',params:{id}});
        write({requestId:'new',model:'fixture',messages:[]});
        menu('during-open');
        await next;await tick();
        emit({kind:'starting'});
        actorControls({cancel:()=>{}});
        await tick();
        actorControls({request:async(method,params)=>({method,echo:params.id})});
        await tick();
        menu('during-turn');await tick();
        emit({kind:'done'});actorReady();
        pipe.end();await rows.next();
        """
        result = subprocess.run(['node','--input-type=module','-e',script], cwd=ROOT,
            env={**os.environ,'NATSUM_NATIVE_ACTOR':'1','NATSUM_NATIVE_PROFILE':str(self.root)},
            capture_output=True,text=True,check=True,timeout=10)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([r['kind'] for r in rows],['starting','native_response','native_response','done','actor_ready'])
        self.assertEqual([r['result'] for r in rows[1:3]],
                         [{'method':'commands/list','echo':phase} for phase in ('during-open','during-turn')])

    def test_runtime_cancel_matches_queued_preparing_and_admitted_request_ids(self):
        script = r"""
        import {PassThrough} from 'node:stream';
        import {setImmediate as tick} from 'node:timers/promises';
        import {requests,admitActorTurn,actorControls,emit} from './backend/native-runtime.mjs';
        const pipe=new PassThrough();
        Object.defineProperty(process,'stdin',{value:pipe});
        const rows=requests(), next=rows.next();
        const write=frame=>pipe.write(JSON.stringify(frame)+'\n');
        const cancel=requestId=>write({kind:'cancel',requestId});
        const start=requestId=>write({requestId,model:'fixture',messages:[]});
        actorControls({cancel:()=>emit({kind:'interrupt'})});
        start('queued');cancel('queued');
        start('opening');start('live');start('next');
        await next;
        emit({kind:'done',admitted:admitActorTurn()});
        await rows.next();cancel('opening');
        emit({kind:'done',admitted:admitActorTurn()});
        await rows.next();
        const admitted=admitActorTurn();
        cancel('opening');await tick();
        emit({kind:'text',text:'ready'});
        cancel('live');cancel('live');await tick();
        emit({kind:'done',requestId:'other-background'});
        emit({kind:'done',admitted});
        await rows.next();cancel('live');await tick();
        emit({kind:'done',admitted:admitActorTurn()});
        pipe.end();await rows.next();
        """
        result = subprocess.run(['node','--input-type=module','-e',script], cwd=ROOT,
            env={**os.environ, 'NATSUM_NATIVE_ACTOR':'1', 'NATSUM_NATIVE_PROFILE':str(self.root)},
            capture_output=True, text=True, timeout=8, check=True)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([(e['requestId'],e['kind'],e.get('admitted'),e.get('cancelled')) for e in events], [
            ('queued','done',False,True), ('opening','done',False,True), ('live','text',None,None),
            ('live','interrupt',None,None), ('other-background','done',None,None), ('live','done',True,True),
            ('next','done',True,None)])

    def test_close_releases_independent_actors_together_without_holding_registry_lock(self):
        arrivals=threading.Barrier(3,timeout=4)
        closed=[]
        def close():
            with self.pool.lock:self.assertTrue(self.pool.closed)
            arrivals.wait()
            closed.append(True)
        self.pool.actors={i:SimpleNamespace(close=close) for i in range(3)}
        self.pool.close()
        self.pool.close()
        self.assertEqual(closed,[True]*3)

    def test_close_terminates_only_owned_process_group(self):
        self.run_turn("a", "start")
        outside = subprocess.Popen([sys.executable, "-c", "import time;time.sleep(60)"], start_new_session=True)
        try:
            self.pool.close()
            self.assertIsNotNone(self.launched[0].process.poll())
            self.assertIsNone(outside.poll())
            events = list(self.pool.stream(self.bridge, "closed", self.active(), self.payload()))
            self.assertEqual(events[-1]["kind"], "error")
        finally: outside.terminate(); outside.wait()


class NativeRelayPolicyTests(unittest.TestCase):
    def test_native_compaction_keeps_its_own_budget_and_reasoning(self):
        from native import apply_session
        policy = {"nativeRuntime": True, "model": "fixture-model", "reasoning_effort": "high", "max_tokens": 65536}
        cases = [
            ("/v1/responses", {"reasoning": {"effort": "none"}, "max_output_tokens": 2048}, {"reasoning": {"effort": "none"}, "max_output_tokens": 2048}),
            ("/v1/chat/completions", {"reasoning_effort": "none", "max_completion_tokens": 100000}, {"reasoning_effort": "none", "max_completion_tokens": 65536}),
            ("/v1/responses/compact", {}, {}), ("/v1/messages/count_tokens", {}, {}),
        ]
        for path, body, expected in cases:
            with self.subTest(path=path):
                result = apply_session(path, body, policy)
                for key, value in expected.items(): self.assertEqual(result[key], value)
                if path.endswith(("compact", "count_tokens")):
                    self.assertFalse(any(key.startswith("max_") for key in result))
        self.assertEqual(apply_session("/v1/responses", {}, policy)["max_output_tokens"], 65536)


if __name__ == "__main__": unittest.main()
