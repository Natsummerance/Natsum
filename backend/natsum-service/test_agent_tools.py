"""Local agent, approval and protocol regressions. Only temporary fixture files."""
import json
import os
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from agents import Agent, Approvals, Budget
from modes import Modes
from omlx import ActiveRequest, ModelError
from service import Workspace
from preferences import Preferences, dumps_plugin_ids
from tool_wire import CHAT, MESSAGES, RESPONSES, Round, with_tools
from workspace_tools import AVAILABLE, READ_TOOLS, commit, prepare, read


class LocalToolsTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="natsum-actions-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "work"
        self.root.mkdir()
        self.file = self.root / "note.txt"
        self.file.write_text("一二三\n37\n")
        self.ws = Workspace(str(self.root))
        self.addCleanup(self.ws.close)
        self.server = SimpleNamespace(workspace=self.ws, mcp=None, approvals=Approvals(), omlx=None)
        self.active = ActiveRequest()
        self.active.executor = "natsum"
        self.emitted = []

    def agent(self, mode="workspace-write", **prefs):
        return Agent(self.server, self.active, "fixture", {}, mode, prefs, self.emitted.append)

    def test_real_edit_create_and_no_stale_commit(self):
        change = prepare(self.ws, "edit_file", {"path":"note.txt","old_text":"37","new_text":"42"})
        self.assertIn("+42", change["preview"])
        commit(self.ws, change, self.active.cancelled)
        self.assertEqual(self.file.read_text(), "一二三\n42\n")
        with self.assertRaises(ValueError):
            commit(self.ws, change, self.active.cancelled)
        commit(self.ws, prepare(self.ws,"make_directory",{"path":"src"}), self.active.cancelled)
        commit(self.ws, prepare(self.ws,"write_file",{"path":"src/file","content":"中文"}), self.active.cancelled)
        self.assertEqual((self.root / "src/file").read_text(), "中文")
        self.assertEqual(read(self.ws,"search_files",{"query":"中文"},self.active.cancelled,{})["matches"][0]["path"], "src/file")
        self.assertEqual(len(read(self.ws,"list_files",{},self.active.cancelled,{})["entries"]),2)
        self.assertFalse(any(self.root.rglob(".natsum-write-*")))

    def test_paths_links_and_cancellation(self):
        os.symlink(self.file, self.root / "redirect")
        for path in ("../outside", "/tmp/outside", ".natsum/mcp.json", "redirect", ".env.local", ".git/config"):
            with self.subTest(path=path), self.assertRaises((ValueError, OSError)):
                prepare(self.ws, "write_file", {"path":path,"content":"bad"})
        change = prepare(self.ws,"write_file",{"path":"note.txt","content":"bad"})
        self.active.cancel()
        with self.assertRaises(ValueError):
            commit(self.ws,change,self.active.cancelled)
        self.assertEqual(self.file.read_text(),"一二三\n37\n")

    @unittest.skipUnless(AVAILABLE, "macOS sandbox needed")
    def test_inspection(self):
        (self.root / ".env").write_text("PRIVATE_FIXTURE")
        out = read(self.ws, "inspect_shell", {"command":"cat note.txt; cat .env; echo bad > other"}, self.active.cancelled, {})
        self.assertIn("37", out["output"], out)
        self.assertNotIn("PRIVATE_FIXTURE", out["output"])
        self.assertFalse((self.root / "other").exists())

    def test_permission_catalog_and_defaults(self):
        modes = Modes()
        get = {"sessionId":"current","op":"get"}
        initial = modes.change(get)
        self.assertEqual([o["value"] for o in initial["permissionCatalog"]["options"]],
                         ["read-only", "workspace-write", "danger-full-access"])
        self.assertEqual(initial["permissions"]["currentValue"], "workspace-write")
        prefs = {"defaultPermission": "read-only"}
        self.assertEqual(modes.change(get,prefs)["permissions"]["currentValue"], "workspace-write")
        self.assertEqual(modes.change({**get,"sessionId":"new"},prefs)["permissions"]["currentValue"], "read-only")
        for invalid in ["selected","text","auto-edit"]:
            with self.assertRaises(ModelError):
                modes.change({**get,"op":"permission","value":invalid})

    def test_automatic_plan_routing_requires_a_plan_kernel_and_read_only(self):
        modes=Modes(lambda:None)
        state=modes.change({'op':'plan','sessionId':'plan-test','active':True})
        task={'kind':'chat'}
        modes.apply({'executor':'auto','sessionId':'plan-test','modeRevision':state['revision'],
            'messages':[{'role':'user','content':'Plan'}]},self.root,{},task=task)
        self.assertEqual(task['kind'],'plan')
        self.assertIn('planMode',task['requirements'])
        self.assertNotIn(task['permission'],('workspace-write','danger-full-access'))

    def test_session_team_switch_controls_native_tool_schemas_and_execution(self):
        from history import History
        history = History(str(self.root.parent / "team.db"), str(self.root), None)
        self.addCleanup(history.close)
        modes = Modes(lambda: history)
        get = {"op":"get","sessionId":"team-test"}
        self.assertTrue(modes.change(get)["teamEnabled"])
        active = Agent(self.server, self.active, "running", {}, "read-only", {}, self.emitted.append,
                       team_guard=lambda: modes.team_enabled("team-test"))
        self.assertIn("delegate_tasks",active.by_name)
        disabled = modes.change({**get,"op":"team","enabled":False})
        self.assertFalse(disabled["teamEnabled"])
        self.assertFalse(Modes(lambda: history).change(get)["teamEnabled"])
        self.assertTrue(modes.change({**get,"sessionId":"independent"})["teamEnabled"])
        task = {"kind":"chat"}
        messages = [{"role":"user","content":"fixture"}]
        modes.apply({"sessionId":"team-test","modeRevision":disabled["revision"],"messages":messages},self.ws,task=task)
        agent = Agent(self.server,self.active,"disabled",{},"read-only",{},self.emitted.append,team_enabled=task["teamEnabled"])
        self.assertNotIn("delegate_tasks",agent.by_name)
        for path in (CHAT,MESSAGES,RESPONSES):
            wire=with_tools(path,{"messages":messages},agent.functions)
            self.assertNotIn("delegate_tasks",json.dumps(wire))
        call = {"name":"delegate_tasks","arguments":json.dumps({"tasks":[{"role":"r","task":"s"}]})}
        for attempt in (active,agent):
            result=json.loads(attempt.execute(call))
            self.assertIn("未开放",result["error"])
            self.assertEqual(self.emitted[-1]["state"],"failed")
        with self.assertRaises(ModelError):
            modes.change({**get,"op":"team","enabled":"false"})
        prefs={"natsumDumpsDisabledPlugins":["@dumps/dumps-client-ui-agent-team"]}
        with self.assertRaises(ModelError):
            modes.change({**get,"op":"team","enabled":True},prefs)
        self.assertFalse(modes.change(get,prefs)["teamAvailable"])
        self.assertTrue(modes.change({**get,"op":"team","enabled":True})["teamEnabled"])
        self.assertTrue(Modes(lambda: history).change(get)["teamEnabled"])

    def test_plan_limits_actions_and_child_cancellation(self):
        modes = Modes()
        modes.change({"sessionId":"s", "op":"permission", "value":"danger-full-access"})
        state = modes.change({"sessionId":"s", "op":"plan", "active":True})
        task = {"kind":"chat"}
        modes.apply({"executor":"codex","sessionId":"s", "modeRevision":state["revision"], "messages":[{"role":"user","content":"plan"}]},self.ws,task=task)
        self.assertEqual(task, {"kind":"plan","planRevision":state["revision"],"modeRevision":state["revision"],
                                "planActive":True,"permission":"read-only","manualApproval":False,"teamEnabled":True,"sessionId":"s",
                                "preset":"standard","requirements":["planMode","nativePlan"]})
        self.assertNotIn("write_file", self.agent(task["permission"],maxDepth=0).by_name)
        self.assertNotIn("delegate_tasks", self.active.agent.by_name)
        child = ActiveRequest()
        self.active.add_child(child)
        self.active.cancel()
        self.assertTrue(child.cancelled.is_set())

    def test_rejection_replay_and_auto_edit(self):
        call = {"name":"write_file","arguments":json.dumps({"path":"a","content":"42"})}
        self.active.runtime_context={"manualApproval": True}
        agent = self.agent("read-only")
        def respond(event):
            if event["kind"] == "approval":
                args = {"requestId":event["requestId"], "id":event["id"], "allow":False}
                with self.assertRaises(ModelError):
                    self.server.approvals.respond({**args, "requestId":"other"})
                self.server.approvals.respond(args)
                with self.assertRaises(ModelError):
                    self.server.approvals.respond({**args, "allow":True})
            self.emitted.append(event)
        agent.emit = respond
        self.assertIn("error",json.loads(agent.execute(call)))
        self.assertIn("error",json.loads(agent.execute(call)))
        self.assertEqual(sum(e["kind"]=="approval" for e in self.emitted),1)
        self.assertFalse((self.root / "a").exists())
        self.assertTrue(json.loads(self.agent("workspace-write",approvalPrompts=True).execute(call))["created"])
        self.assertEqual((self.root / "a").read_text(),"42")

    def test_autonomous_reads_followup_and_usage(self):
        agent = self.agent("read-only")
        inputs = []
        def stream(bridge,active,data,turn,proxy):
            inputs.append(data)
            turn.finished = True
            if len(inputs)==1:
                for i in range(2):
                    turn.parts[i]={"name":"read_file","arguments":'{"path":"note.txt"}'}
            else:
                yield {"kind":"text","text":"37"}
            turn.usage={"completion_tokens":10,"prompt_tokens":50,"generation_duration":0.5}
        with patch("agents.request_stream",stream):
            frames = list(agent.rounds(CHAT,{"messages":[{"role":"user","content":"test"}]}))
        self.assertEqual([e["kind"] for e in frames],["text","done"])
        self.assertEqual([e["role"] for e in inputs[1]["messages"][-2:]], ["tool","tool"])
        self.assertIn("37",inputs[1]["messages"][-1]["content"])
        self.assertEqual(agent.budget.metrics["generation_tokens_per_second"],20)
        self.assertEqual(agent.budget.metrics["model_steps"],2)
        self.assertEqual(agent.budget.metrics["last_prompt_tokens"],50)
        self.assertEqual(agent.budget.metrics["prompt_tokens"],100)
        self.assertEqual(len([item for item in self.emitted if item.get("state")=="succeeded" and item["step"]==1]),2)


class ToolWireTest(unittest.TestCase):
    def test_three_native_protocols(self):
        args = '{"path":"note.txt"}'
        for path in (CHAT, RESPONSES, MESSAGES):
            with self.subTest(path=path):
                data = with_tools(path,{"messages":[{"role":"user","content":"read"}],"input":[]}, READ_TOOLS)
                turn = Round(path)
                if path == CHAT:
                    for part in ({"name":"read_file","arguments":args[:6]}, {"arguments":args[6:]}):
                        list(turn.capture({"choices":[{"delta":{"tool_calls":[{"id":"t","function":part}]}}]}))
                    turn.finished = True
                elif path == RESPONSES:
                    list(turn.capture({"type":"response.output_item.done","output_index":0,"item":{
                        "type":"function_call","name":"read_file","call_id":"t","arguments":args}}))
                    list(turn.capture({"type":"response.completed","response":{}}))
                else:
                    list(turn.capture({"type":"content_block_start","index":0,"content_block":{
                        "type":"tool_use","id":"t","name":"read_file","input":{}}}))
                    list(turn.capture({"type":"content_block_delta","index":0,"delta":{"type":"input_json_delta","partial_json":args}}))
                    list(turn.capture({"type":"message_stop"}))
                calls = turn.calls()
                self.assertEqual(calls, [{"id":"t","name":"read_file","arguments":args}])
                updated = turn.followup(data,calls,["success"])
                self.assertIn("success",json.dumps(updated))
                self.assertIn("t",json.dumps(updated))

    def test_incomplete_or_duplicate_call_is_never_run(self):
        t = Round(CHAT)
        t.parts[0]={"id":"dup","name":"write_file","arguments":"{}"}
        with self.assertRaises(ModelError):
            t.calls()
        t.finished = True
        t.parts[1]=dict(t.parts[0])
        with self.assertRaises(ModelError):
            t.calls()
        del t.parts[1]
        list(t.capture({"choices":[{"finish_reason":"length"}]}))
        with self.assertRaises(ModelError):
            t.calls()

    def test_plugin_inventory_allowlist(self):
        ids = dumps_plugin_ids()
        self.assertEqual(len(ids), 113)
        plugin = next(iter(ids))
        prefs = Preferences()
        def save(value, revision=0):
            return prefs.call({"patch":{"natsumDumpsDisabledPlugins":value},"expectedRevision":revision}, None)
        for invalid in ([plugin, plugin], ["unknown"], [None], {}):
            with self.assertRaises(ModelError):
                save(invalid)
        self.assertEqual(save([plugin])["values"]["natsumDumpsDisabledPlugins"], [plugin])
        self.assertEqual(save([],1)["values"]["natsumDumpsDisabledPlugins"], [])

    def test_incomplete_metrics_are_not_reported_as_real_speed(self):
        budget = Budget({})
        budget.record({"completion_tokens":12,"generation_duration":1},True)
        result = budget.record({"completion_tokens":8},False)
        self.assertNotIn("generation_tokens_per_second", result)
        self.assertNotIn("generation_duration", result)

