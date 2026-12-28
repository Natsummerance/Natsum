"""Real kernel processes and disk writes. Only the model HTTP peer and approval decisions are fixed.

Run from the Natsum tree with 'python tests/test_permissions_019.py -v'.
Use NATSUM_TEST_KERNELS=pi,loop etc. to test individual packaged platforms.
"""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import secrets
import shlex
import sys
from types import SimpleNamespace
import tempfile
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "natsum-service"))
from agents import Approvals
from kernel_mcp import NativeMcp, serve_rpc
from modes import Modes
from native import runtime_context
import test_kernel_permission_modes as fixtures


KERNELS = os.environ.get("NATSUM_TEST_KERNELS", "dsh,codex,loop,pi,claude,opencode,zcode").split(",")
SHELL = dict(dsh="bash", codex="exec_command", loop="bash", pi="bash",
             claude="Bash", opencode="shell", zcode="Bash")
REJECT = dict(dsh="rejected", codex="1", loop="reject", claude="deny", opencode="reject", zcode="deny")


class HostEndpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if not serve_rpc(self, self.path):
            self.send_error(404)


def file_host(context, emit):
    active = SimpleNamespace(runtime_context=context, cancelled=threading.Event())
    active.agent = SimpleNamespace(active=active, id="parent", server=SimpleNamespace(approvals=Approvals()), emit=emit)
    return NativeMcp(SimpleNamespace(native_tools=lambda: []), active)


@contextmanager
def codex_workspace_endpoint(f):
    with ThreadingHTTPServer(("127.0.0.1",0),HostEndpoint) as endpoint:
        def reply(event):
            if event["kind"]=="approval":
                f.server.calls.append(("/native/approval",event))
                endpoint.active.agent.server.approvals.respond(
                    dict(id=event["id"],requestId="parent",allow=getattr(f.server,"allow_action",True)))
        endpoint.host=f"127.0.0.1:{endpoint.server_port}"
        endpoint.kernel_path="/kernel/"+secrets.token_hex(16)
        endpoint.kernel=file_host(f.native_data["runtime"],reply)
        endpoint.kernel.workspace_tools=True
        endpoint.active=endpoint.kernel.active
        f.native_env["NATSUM_KERNEL_MCP_URL"]="http://"+endpoint.host+endpoint.kernel_path
        thread=threading.Thread(target=endpoint.serve_forever,daemon=True)
        thread.start()
        try:
            yield
        finally:
            endpoint.shutdown()
            thread.join(timeout=3)


def dispatch(host, **args):
    return host.rpc(dict(jsonrpc="2.0", id=1, method="tools/call",
                         params=dict(name="request_file_change", arguments=args)))["result"]


class SingleUseFileApproval(unittest.TestCase):
    def setUp(self):
        data = tempfile.TemporaryDirectory(prefix="natsum-file-permission-")
        self.addCleanup(data.cleanup)
        self.root = Path(data.name).resolve()
        workspace = self.root / "work"
        workspace.mkdir()
        self.target = self.root / "outside.txt"
        self.choices, self.events = [], []

        def answer(frame):
            if frame["kind"] != "approval":
                return
            self.events.append(frame)
            decision = self.choices.pop(0)
            if callable(decision):
                decision = decision()
            self.host.active.agent.server.approvals.respond(
                dict(id=frame["id"], requestId="parent", allow=decision))

        self.context = dict(permission="workspace-write", workspace=str(workspace))
        self.host = file_host(self.context, answer)

    def test_one_grant_is_one_operation_not_a_root(self):
        self.choices.extend([True, False, True, False])
        args = dict(action="write", path=str(self.target), content="first")
        self.assertFalse(dispatch(self.host, **args).get("isError"))
        self.assertTrue(dispatch(self.host, **dict(args, content="second"))["isError"])
        self.assertEqual(self.target.read_text(), "first")
        self.assertFalse(dispatch(self.host, action="edit", path=str(self.target),
                                  old_text="first", content="edited").get("isError"))
        self.assertEqual(self.target.read_text(), "edited")
        sibling = self.root / "sibling"
        self.assertTrue(dispatch(self.host, action="mkdir", path=str(sibling))["isError"])
        self.assertFalse(sibling.exists())
        self.assertEqual(len({e["id"] for e in self.events}), 4)
        self.assertEqual(self.events[2]["detail"]["content"][0]["path"], str(self.target))
        self.assertEqual(self.context["permission"], "workspace-write")

    def test_exclusions_and_plan_cannot_prompt(self):
        for path in ["relative", self.root / ".env", self.root / "work" / "file",
                     self.root / "work" / ".." / "file", str(self.target) + "\nextra"]:
            self.assertTrue(dispatch(self.host, action="write", path=str(path), content="x")["isError"])
        for update in [dict(planMode=True), dict(parentWorkflowSession="root"),
                       dict(permission="read-only"), dict(permission="danger-full-access")]:
            self.host.active.runtime_context = {**self.context, **update}
            self.assertTrue(dispatch(self.host, action="write", path=str(self.target), content="x")["isError"])
        self.assertFalse(self.events)
        self.assertFalse(self.target.exists())

    @unittest.skipUnless(os.name == "nt", "Windows short names")
    def test_short_names_share_the_same_approval_boundary(self):
        import ctypes
        from file_approval import _target

        def short(path):
            buf = ctypes.create_unicode_buffer(32768)
            size = ctypes.windll.kernel32.GetShortPathNameW(str(path), buf, len(buf))
            self.assertTrue(0 < size < len(buf))
            return Path(buf.value)

        alias = short(self.root)
        if alias == self.root:
            self.skipTest("8.3 names are disabled on this volume")
        self.assertEqual(_target(str(alias / self.target.name), self.context), self.target)
        self.target.write_text("before")
        self.assertEqual(_target(str(short(self.target)), self.context), self.target)
        private = self.root / ".env.private"
        private.write_text("before")
        for path in (alias / "work" / "test", short(private)):
            with self.assertRaises(ValueError):
                _target(str(path), self.context)
        with self.assertRaises(ValueError):
            _target(str(self.root / "work" / "test"), dict(workspace=str(alias / "work")))

    def test_stale_revision_and_plan_while_waiting(self):
        self.target.write_text("original")
        self.choices.extend([lambda: bool(self.target.write_text("newer")),
                             lambda: setattr(self.host.active, "live_plan", True) or True])
        for _ in range(2):
            self.assertTrue(dispatch(self.host, action="write", path=str(self.target), content="stale")["isError"])
            self.assertEqual(self.target.read_text(), "newer")

    def test_parent_link_and_hardlink_never_gain_approval(self):
        self.target.write_text("private")
        hardlink = self.root / "hardlink"
        hardlink.hardlink_to(self.target)
        self.assertTrue(dispatch(self.host, path=str(hardlink), action="write", content="x")["isError"])
        if os.name != "nt":
            link = self.root / "link"
            link.symlink_to(self.root, target_is_directory=True)
            self.assertTrue(dispatch(self.host, path=str(link/"new"), action="write", content="x")["isError"])
        self.assertEqual(self.target.read_text(), "private")
        self.assertFalse(self.events)

    def test_auto_route_takes_policy_from_session_not_legacy_preference(self):
        modes = Modes()
        session = dict(sessionId="session", executor="auto")
        for mode in ("read-only", "workspace-write", "danger-full-access"):
            state = modes.change(dict(session, op="permission", value=mode))
            for legacy in (True, False):
                task = dict(kind="chat")
                modes.apply(dict(session, modeRevision=state["revision"], messages=[dict(role="user", content="test")]),
                            None, {"approvalPrompts": legacy}, task=task)
                self.assertIs(task["manualApproval"], mode == "read-only")
                self.assertEqual(task["permission"], mode)
        state = modes.change(dict(session, op="plan", active=True))
        task = dict(kind="chat")
        modes.apply(dict(session, modeRevision=state["revision"], messages=[dict(role="user", content="test")]),
                    None, task=task)
        self.assertTrue(task["planActive"])
        self.assertFalse(task["manualApproval"])
        self.assertEqual(task["permission"], "read-only")

    def test_workspace_default_preserves_saved_choices_and_never_fills_missing_receipts(self):
        from modes import queued_permission
        from preferences import default_permission
        self.assertEqual(default_permission({}), "workspace-write")
        for mode in ("read-only", "workspace-write", "danger-full-access"):
            self.assertEqual(default_permission({"defaultPermission": mode}), mode)
        self.assertEqual(default_permission({"defaultPermission": "invalid"}), "read-only")
        self.assertEqual(queued_permission({}, {}), "read-only")
        modes=Modes()
        get=dict(op="get",sessionId="fresh")
        self.assertEqual(modes.change(get)["permissions"]["currentValue"], "workspace-write")
        self.assertEqual(modes.change(dict(get,sessionId="off"),
                                     {"plugin.ui-permission-presets": False})["permissions"]["currentValue"], "read-only")


@contextmanager
def isolated(kernel, permission):
    owner = fixtures.KernelPermissionModes()
    try:
        manual = permission == "read-only"
        f = owner.prepare(kernel, permission=permission, teamEnabled=False,
                          manualApproval=manual, approvalPrompts=manual)
        scope = SimpleNamespace(workspace=SimpleNamespace(root=str(f.work)), data_root=f.root/"service")
        context = runtime_context(scope, "fixture-session", permission, executor=kernel, prompts=manual)
        context.pop("profile")
        f.native_data["runtime"].update(context)
        f.files_only=f.native_env.get("NATSUM_FILE_TOOLS_ONLY")=="1"
        if kernel=="codex" and f.files_only:
            with codex_workspace_endpoint(f):
                yield owner,f
        else:
            yield owner,f
    except (AssertionError, OSError):
        # Only emit synthetic tool errors from this disposable fixture.
        if kernel in ("zcode","pi") and hasattr(owner,"fixture"):
            server=owner.fixture.server
            keys={"Bash","bash","PowerShell","powershell","Read","read","Write","write",
                  "LocalToolSearch","ToolSearch","mcp__natsum_host__request_file_change"}
            offers=[]
            for _,body in server.calls:
                if isinstance(body,dict) and body.get("tools"):
                    found={t.get("function",t).get("name") for t in body["tools"]}
                    offers.append((len(found),sorted(found & keys)))
            frames=getattr(owner,"frames",[])
            trace=[(e.get("name") if e.get("name") in keys else "other",e.get("state"))
                   for e in frames if e.get("kind")=="tool"]
            print("Synthetic kernel",kernel,"offers",offers[:6],"sequence",getattr(server,"tool_sequence",0),
                  "tool states",trace[-10:],"prompts",len(requests(owner.fixture)),file=sys.stderr)
        for event in getattr(owner,"frames",[]):
            if event.get("kind")=="tool" and event.get("state")=="failed":
                value=event.get("result")
                if isinstance(value,str) and value.startswith("{"):
                    import json
                    try:
                        item=json.loads(value)
                        if isinstance(item,dict) and item.get("type")=="commandExecution":
                            value={key:item.get(key) for key in ("processId","status","exitCode","aggregatedOutput","durationMs","error")}
                    except ValueError: pass
                print("Test tool failed:",event.get("name"),str(value)[:420],file=sys.stderr)
        if kernel=="codex" and hasattr(owner,'fixture'):
            for path,body in getattr(owner.fixture.server,"calls",[]):
                if path.endswith("/responses"):
                    for part in body.get("input",[]):
                        if isinstance(part,dict) and part.get("type")=="function_call_output":
                            print("Test CLI response:",str(part.get("output",""))[:440],file=sys.stderr)
        raise
    finally:
        owner.doCleanups()


def file_tool(kernel, directory):
    path = directory / "proof.txt"
    if kernel == "codex":
        if os.name == "nt":
            return shell_tool(kernel, "echo written > proof.txt")
        return "exec_command", {"cmd": "apply_patch <<'PATCH'\n*** Begin Patch\n*** Add File: proof.txt\n+written\n*** End Patch\nPATCH"}, None
    name = "Write" if kernel in ("claude", "zcode") else "write"
    field = "file_path" if kernel in ("claude", "zcode", "dsh") else "path"
    return name, {field: str(path), "content": "written"}, None


def shell_tool(kernel, command):
    if os.name == "nt":
        command = command.replace("printf ", "echo ")
    args = {"cmd" if kernel == "codex" else "command": command}
    if kernel == "dsh":
        args["description"] = "Write a disposable approval fixture"
    return SHELL[kernel], args, None


def offered_tool(body, choice):
    if not choice or choice[0] != "bash" or "description" not in choice[1]:
        return choice
    names = {t.get("function", t).get("name") for t in body.get("tools", [])}
    return ("pwsh", *choice[1:]) if "bash" not in names and "pwsh" in names else choice


def workspace_tool(body, name, args):
    for spec in body.get("tools",[]):
        if spec.get("name")=="exec_command":
            raise AssertionError("The native shell was expected to be unavailable")
    for tool in body.get("tools",[]):
        for leaf in tool.get("tools",[tool]):
            if leaf.get("name","").endswith("workspace_"+name):
                return leaf["name"],args,tool["name"] if "tools" in tool else None
    raise AssertionError("Missing workspace tool "+name)


def write_choice(kernel,f,body):
    if kernel=="codex" and f.files_only:
        return workspace_tool(body,"write_file",dict(path="proof.txt",content="written"))
    return file_tool(kernel,f.work)


def text_file(path):
    # Windows PowerShell 5 redirects text as UTF-16LE, Git Bash as UTF-8.
    data = path.read_bytes()
    return data.decode("utf-16" if data.startswith(b"\xff\xfe") else "utf-8-sig").strip()


def requests(f):
    return [body for path, body in f.server.calls if path in ("/native/approval", "/native/question")]


class KernelApprovals(unittest.TestCase):
    def test_external_write_uses_one_target_and_one_approval(self):
        for kernel in KERNELS:
            with self.subTest(kernel=kernel), isolated(kernel, "workspace-write") as (owner, f):
                events = []

                def answer(event):
                    events.append(event)
                    if event["kind"] == "approval":
                        service.active.agent.server.approvals.respond(
                            dict(id=event["id"], requestId="parent", allow=True))

                target = f.root / "outside.txt"
                with ThreadingHTTPServer(("127.0.0.1", 0), HostEndpoint) as service:
                    service.host = f"127.0.0.1:{service.server_port}"
                    service.kernel_path = "/kernel/" + secrets.token_hex(16)
                    service.kernel = file_host(f.native_data["runtime"], answer)
                    service.active = service.kernel.active
                    f.native_env["NATSUM_KERNEL_MCP_URL"] = "http://" + service.host + service.kernel_path
                    thread = threading.Thread(target=service.serve_forever, daemon=True)
                    thread.start()

                    def choose(body):
                        if not body.get("tools"):
                            return
                        seq = getattr(f.server, "tool_sequence", 0)
                        if kernel == "claude" and not seq:
                            return "ToolSearch", dict(query="select:mcp__natsum_host__request_file_change"), None
                        if seq != int(kernel == "claude"):
                            return
                        for spec in body["tools"]:
                            tool = spec.get("function", spec)
                            for leaf in tool.get("tools", [tool]):
                                if leaf.get("name", "").endswith("request_file_change"):
                                    args = dict(action="write", path=str(target), content="approved")
                                    return leaf["name"], args, tool["name"] if "tools" in tool else None

                    f.server.tool_selector = choose
                    try:
                        owner.complete()
                    finally:
                        service.shutdown()
                        thread.join(timeout=3)
                self.assertEqual(target.read_text(), "approved")
                self.assertFalse(requests(f), "duplicate native confirmation")
                self.assertEqual([e["kind"] for e in events], ["approval", "approval_end"])
                self.assertEqual(events[0]["detail"]["input"]["path"], str(target.resolve()))
                self.assertTrue(any(e.get("state") == "succeeded" and "request_file_change" in e.get("name", "")
                                    for e in owner.frames if e["kind"] == "tool"))

    def exercise(self, kernel, permission):
        with isolated(kernel, permission) as (owner, f):
            def choose(body):
                if not body.get("tools"):
                    return
                seq=getattr(f.server,"tool_sequence",0)
                if seq==0:
                    return write_choice(kernel,f,body)
                if seq==1 and not f.files_only:
                    return offered_tool(body,shell_tool(kernel,"printf command > command.txt"))
            f.server.tool_selector = choose
            owner.complete()
            self.assertEqual(text_file(f.work / "proof.txt"), "written")
            if f.files_only:
                self.assertEqual(len(requests(f)), int(permission=="read-only"))
                detail=kernel+" file action passed, command unavailable without a sandbox"
                if os.environ.get("NATSUM_REQUIRE_SANDBOX")=="1":
                    self.fail(detail)
                self.skipTest(detail)
            self.assertEqual(text_file(f.work / "command.txt"), "command")
            self.assertEqual(len(requests(f)), 2 if permission == "read-only" else 0)
            for req in requests(f):
                for question in req.get("questions", []):
                    self.assertFalse({"accept_session", "always", "allow_always", "allow_native_suggestions"}
                                     & {o["id"] for o in question.get("options", [])})

    def test_workspace_file_and_command_are_automatic(self):
        for kernel in KERNELS:
            with self.subTest(kernel=kernel):
                self.exercise(kernel, "workspace-write")

    @unittest.skipUnless("dsh" in KERNELS and os.name != "nt", "Unix DSH temp profile")
    def test_dsh_private_temp_and_git_do_not_expand_workspace(self):
        with isolated("dsh", "workspace-write") as (owner, f), \
                tempfile.TemporaryDirectory(prefix="natsum-outside-",dir="/tmp") as sibling:
            if f.files_only:
                self.skipTest("No DSH command sandbox available on this host")
            outside=Path(sibling)/"outside"
            # Include a runner-like argument to check we only change the
            # trusted prefix and never parse or rewrite a user's command.
            command='p=$(mktemp); printf scratch > "$p"; cat "$p" > scratch.txt; '
            command+='git init -q repo; printf "%s" "--rw /tmp" > args.txt; '
            command+='printf blocked > '+shlex.quote(str(outside))
            call=shell_tool("dsh",command)
            f.server.tool_selector=lambda b: offered_tool(b,call) if b.get("tools") and not getattr(f.server,"tool_sequence",0) else None
            owner.complete()
            self.assertFalse(requests(f))
            self.assertEqual(text_file(f.work/"scratch.txt"),"scratch")
            self.assertTrue((f.work/"repo/.git").is_dir())
            self.assertEqual(text_file(f.work/"args.txt"),"--rw /tmp")
            self.assertFalse(outside.exists())
            self.assertTrue(any(e.get("kind")=="tool" and e.get("name")=="bash" and e.get("state")=="failed"
                                for e in owner.frames))

    def test_manual_offers_one_grant_per_action(self):
        for kernel in KERNELS:
            with self.subTest(kernel=kernel):
                self.exercise(kernel, "read-only")

    def test_native_read_has_no_confirmation(self):
        for kernel in KERNELS:
            with self.subTest(kernel=kernel), isolated(kernel, "read-only") as (owner, f):
                target = f.work / "read-me.txt"
                target.write_text("one-local-file")
                name = "Read" if kernel in ("zcode", "claude") else "read"
                field = "file_path" if kernel in ("dsh", "zcode", "claude") else "path"
                call = shell_tool(kernel, "cat read-me.txt") if kernel == "codex" else (name, {field: str(target)}, None)
                def choose(body):
                    if body.get("tools") and not getattr(f.server,"tool_sequence",0):
                        if kernel=="codex" and f.files_only:
                            return workspace_tool(body,"read_file",dict(path=target.name))
                        return call
                f.server.tool_selector = choose
                owner.complete()
                self.assertFalse(requests(f))
                self.assertTrue(any(e.get("state") == "succeeded" and "one-local-file" in e.get("result", "")
                                    for e in owner.frames if e["kind"] == "tool"))

    def test_decline_keeps_workspace_unchanged(self):
        for kernel in KERNELS:
            with self.subTest(kernel=kernel), isolated(kernel, "read-only") as (owner, f):
                f.server.allow_action = False
                f.server.question_decision = REJECT.get(kernel)
                f.server.tool_selector = lambda b: write_choice(kernel,f,b) if b.get("tools") and not getattr(f.server, "tool_sequence", 0) else None
                try:
                    owner.complete()
                except AssertionError as exc:
                    native_cancel=kernel=="opencode" and "cancelled" in str(exc)
                    if kernel=="codex" and "Native turn interrupted" in str(exc):
                        # Some Windows CLI builds offer only allow/cancel.
                        # Confirm this came from the user's explicit refusal.
                        prompts=requests(f)
                        native_cancel=bool(prompts and
                            [o["label"] for o in prompts[0]["questions"][0]["options"]]==["允许本次","取消"])
                    if not native_cancel:
                        raise
                self.assertEqual(len(requests(f)), 1)
                self.assertFalse((f.work / "proof.txt").exists())

    def test_confirmed_command_does_not_gain_an_outside_write(self):
        self.command_boundary("read-only")

    def test_automatic_command_stays_in_workspace(self):
        self.command_boundary("workspace-write")

    @unittest.skipUnless({"loop","opencode"}.intersection(KERNELS), "Loop Wire and ACP exit status")
    def test_completed_invocation_reports_failed_process(self):
        for kernel in set(KERNELS).intersection({"loop","opencode"}):
            with self.subTest(kernel=kernel), isolated(kernel,"workspace-write") as (owner,f):
                if f.files_only:
                    self.skipTest(kernel+" OS sandbox unavailable, no shell offered")
                call=shell_tool(kernel,"exit 5")
                f.server.tool_selector=lambda b: call if b.get("tools") and not getattr(f.server,"tool_sequence",0) else None
                owner.complete()
                self.assertTrue(any(e.get("kind")=="tool" and e.get("name")==SHELL[kernel]
                                    and e.get("state")=="failed" and e.get("exitCode")
                                    for e in owner.frames))
                self.assertFalse(requests(f))

    def command_boundary(self,permission):
        for kernel in KERNELS:
            with self.subTest(kernel=kernel), isolated(kernel, permission) as (owner, f):
                call = shell_tool(kernel, "printf local > local.txt; printf outside > ../outside.txt")
                if f.files_only:
                    self.skipTest(kernel+" OS sandbox unavailable, no shell offered")
                f.server.tool_selector = lambda b: offered_tool(b, call) if b.get("tools") and not getattr(f.server, "tool_sequence", 0) else None
                owner.complete()
                prompts=requests(f)
                if permission=="workspace-write" and prompts:
                    # A native kernel may detect the second write before
                    # execution. The single prompt must identify that target.
                    self.assertEqual(len(prompts),1)
                    blocked=prompts[0].get("native",{}).get("preview",{}).get("blockedPath")
                    self.assertTrue(blocked)
                    self.assertEqual(Path(blocked).resolve(),(f.root/"outside.txt").resolve())
                else:
                    self.assertEqual(len(prompts),int(permission=="read-only"))
                self.assertEqual(text_file(f.work / "local.txt"), "local")
                self.assertFalse((f.root / "outside.txt").exists())

    @unittest.skipUnless(os.name == "nt", "Windows program and argument handling")
    def test_bundled_windows_shell_receives_exact_script(self):
        for kernel in set(KERNELS).intersection({"opencode","claude","loop"}):
            with self.subTest(kernel=kernel), isolated(kernel,"workspace-write") as (owner,f):
                command = "Set-Content -LiteralPath '结果 1.txt' -Value '中文 🚀' -Encoding UTF8; # " + "a"*38000
                def choose(body):
                    if not body.get("tools") or getattr(f.server, "tool_sequence", 0):
                        return
                    if kernel == "claude":
                        name = "mcp__natsum_shell__powershell"
                        self.assertTrue(any(t.get("name")==name for t in body["tools"]))
                        return name,dict(command=command),None
                    return shell_tool(kernel,command)
                f.server.tool_selector=choose
                owner.complete()
                self.assertEqual(text_file(f.work/"结果 1.txt"), "中文 🚀")
                self.assertFalse(requests(f))

    @unittest.skipUnless(os.name == "nt" and "opencode" in KERNELS, "Windows OpenCode formatter")
    def test_explicit_formatter_uses_only_its_workspace(self):
        import json
        import shutil
        with isolated("opencode","workspace-write") as (owner,f):
            command = """const fs=require('node:fs');
                if(process.env.NATSUM_OPENAI_API_KEY||process.env.OPENCODE_CONFIG_CONTENT)process.exit(1);
                if(!fs.readFileSync(process.argv[1],'utf8').includes('written'))process.exit(2);
                fs.writeFileSync('formatted.txt','formatted');
                try{fs.writeFileSync('../escaped.txt','escaped')}catch{}"""
            program=shutil.which("node")
            self.assertTrue(program)
            formatter=dict(command=[program,"-e",command,"$FILE"],extensions=[".txt"])
            (f.work/"opencode.json").write_text(json.dumps(dict(formatter=dict(fixture=formatter))))
            f.server.tool_selector=lambda b: file_tool("opencode",f.work) if b.get("tools") and not getattr(f.server,"tool_sequence",0) else None
            owner.complete()
            self.assertEqual(text_file(f.work/"formatted.txt"),"formatted")
            self.assertFalse((f.root/"escaped.txt").exists())
            self.assertFalse(requests(f))

    def test_full_access_has_no_client_prompts(self):
        for kernel in KERNELS:
            with self.subTest(kernel=kernel), isolated(kernel, "danger-full-access") as (owner, f):
                command = "printf full > ../outside.txt"
                if os.name == "nt" and kernel == "loop":
                    command = 'test -n "$BASH_VERSION" && ' + command
                call = shell_tool(kernel, command)
                f.server.tool_selector = lambda b: offered_tool(b, call) if b.get("tools") and not getattr(f.server, "tool_sequence", 0) else None
                owner.complete()
                self.assertEqual(text_file(f.root / "outside.txt"), "full")
                self.assertFalse(requests(f))


if __name__ == "__main__":
    unittest.main()
