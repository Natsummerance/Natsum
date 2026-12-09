"""Original local-service factories against disposable files, Git and PTY only."""
from pathlib import Path
import http.server
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/natsum-service"))
from local_features import LocalFeatures
from omlx import ModelError


class LocalFactories(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="natsum-factories-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.work = self.root / "work"
        self.work.mkdir()
        self.worker = LocalFeatures(str(self.work), self.root / "private")
        self.addCleanup(self.worker.close)

    def call(self, service, method, *args):
        return self.worker.call({"service": service, "method": method, "args": list(args)})

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.work), *args], check=True, capture_output=True, text=True).stdout

    def poll(self, subscription, predicate, timeout=4):
        deadline = time.monotonic() + timeout
        values = []
        cursor = 0
        while time.monotonic() < deadline:
            result = self.call("events", "poll", {"id": subscription, "after": cursor})
            cursor = result["cursor"]
            values.extend(row["value"] for row in result["events"])
            if predicate(values): return values
            time.sleep(.04)
        self.fail((subscription, values))

    def test_real_git_relative_paths_and_checkpoint_restore(self):
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Natsum Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        source = self.work / "source.txt"
        source.write_text("first fixture\n", encoding="utf-8")
        self.git("add", "source.txt")
        self.git("commit", "-qm", "Initial fixture")
        scope = {"workspacePath": str(self.work)}
        summary = self.call("git", "getRepositorySummary", scope)
        self.assertTrue(summary["isRepository"])
        self.assertEqual(summary["branchName"], "main")
        first = self.call("gitCheckpoint", "createCheckpoint", scope)
        source.write_text("second fixture\n", encoding="utf-8")
        changes = self.call("git", "getChanges", {**scope, "sourceId": "unstaged"})
        self.assertEqual([row["workspaceRelativePath"] for row in changes], ["source.txt"])
        self.call("git", "stagePaths", {**scope, "paths": ["source.txt"]})
        self.assertEqual(self.git("diff", "--cached", "--name-only").strip(), "source.txt")
        self.call("git", "unstagePaths", {**scope, "paths": ["source.txt"]})
        second = self.call("gitCheckpoint", "createCheckpoint", scope)
        query = {**scope, "fromCheckpointId": first["checkpointId"], "toCheckpointId": second["checkpointId"]}
        self.assertEqual([row["workspaceRelativePath"] for row in self.call("gitCheckpoint", "diffCheckpoints", query)["files"]], ["source.txt"])
        restored = self.call("gitCheckpoint", "restoreBetweenCheckpoints", {**query, "fromCheckpointId": second["checkpointId"], "toCheckpointId": first["checkpointId"]})
        self.assertTrue(restored["success"], restored)
        self.assertEqual(source.read_text(), "first fixture\n")
        with self.assertRaises(ModelError):
            self.call("git", "stagePaths", {**scope, "paths": ["../outside.txt"]})
        for checkpoint in (first, second):
            self.call("gitCheckpoint", "deleteCheckpoint", {**scope, "checkpointId": checkpoint["checkpointId"]})

    def test_file_watcher_dynamic_event_and_path_boundary(self):
        watch = self.call("fileWatcher", "watch", {"path": str(self.work)})
        self.call("events", "subscribe", {"id": "watch-fixture", "service": "fileWatcher", "event": "onDynamicChange", "arg": watch["id"]})
        target = self.work / "watched.txt"
        target.write_text("synthetic watched content", encoding="utf-8")
        values = self.poll("watch-fixture", lambda rows: bool(rows))
        self.assertEqual(values[0]["dirPath"], str(self.work))
        if values[0].get("changedPath"):
            self.assertEqual(values[0]["changedPath"], str(target))
        self.call("events", "unsubscribe", {"id": "watch-fixture"})
        self.call("fileWatcher", "unwatch", watch)
        with self.assertRaises(ModelError):
            self.call("fileWatcher", "watch", {"path": str(self.root)})

    def test_original_terminal_interactive_write_resize_and_exit_events(self):
        terminal = self.call("terminal", "create", {"cols": 80, "rows": 24})
        self.assertEqual(self.call("terminal", "listTerminalIdsUnderPath", {"path": str(self.work)}), [terminal["id"]])
        for suffix, event in (("data", "onDynamicData"), ("exit", "onDynamicExit")):
            self.call("events", "subscribe", {"id": "terminal-" + suffix, "service": "terminal", "event": event, "arg": terminal["id"]})
        self.call("terminal", "resize", {"id": terminal["id"], "cols": 100, "rows": 30})
        self.call("terminal", "write", {"id": terminal["id"], "data": 'printf "native-terminal-proof\\n"; exit\r'})
        output = self.poll("terminal-data", lambda rows: "\nnative-terminal-proof\r\n" in "".join(rows))
        self.assertIn("native-terminal-proof", "".join(output))
        self.assertEqual(self.poll("terminal-exit", lambda rows: bool(rows)), [0])
        for suffix in ("data", "exit"):
            self.call("events", "unsubscribe", {"id": "terminal-" + suffix})
        self.call("terminal", "dispose", {"id": terminal["id"]})

    def test_output_styles_subagents_groups_and_system_metadata(self):
        info = self.call("system", "info")
        self.assertEqual(info["homedir"], str(self.root / "private/features"))
        self.assertIsInstance(self.call("system", "listIntegratedTerminalShells"), list)
        group = self.call("taskGroup", "save", {"title": "Fixture group", "color": "blue"})
        self.assertEqual(self.call("taskGroup", "read")["groups"][0]["id"], group["id"])
        self.call("taskGroup", "ungroup", group["id"])
        self.assertEqual(self.call("taskGroup", "read")["groups"], [])
        style = {"name": "Fixture style", "description": "Synthetic", "content": "Use a fixture style."}
        self.call("outputStyle", "addStyle", {"config": style})
        styles = self.call("outputStyle", "listStyles")["styles"]
        custom = next(row for row in styles if row["name"] == style["name"])
        self.call("outputStyle", "setActiveStyle", {"styleId": custom["id"]})
        self.assertEqual(self.call("outputStyle", "getActiveStyle")["styleId"], custom["id"])
        self.call("outputStyle", "deleteStyle", {"id": custom["id"]})
        self.assertFalse(any(row["id"] == custom["id"] for row in self.call("outputStyle", "listStyles")["styles"]))
        with self.assertRaises(ModelError):
            self.call("outputStyle", "addStyle", {"config": {**style, "name": "../../outside"}})
        agent = self.call("subagents", "createAgent", {"scope": "workspace", "provider": "gloom", "workspacePath": str(self.work),
            "config": {"name": "fixture-agent", "description": "Synthetic helper", "systemPrompt": "Return fixture facts."}})["agent"]
        listed = self.call("subagents", "list", {"workspacePath": str(self.work), "provider": "gloom"})
        self.assertTrue(any(row["id"] == agent["id"] for row in listed["agents"]))
        self.call("subagents", "setEnabled", {"agentId": agent["id"], "enabled": False})
        self.call("subagents", "deleteAgent", {"agentId": agent["id"], "filePath": agent["path"]})
        self.assertFalse(Path(agent["path"]).exists())

    def test_original_git_message_generator_uses_selected_scoped_text_api(self):
        selection = {"providerId": "oMLX", "modelId": "fixture-model", "options": {"reasoningLevel": "high"}}
        class Peer(http.server.BaseHTTPRequestHandler):
            def log_message(self, *_): pass
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.endswith("/settings"):
                    status, value = 200, {"values": {"gloom.nativeModelSelection": selection}}
                elif self.path.endswith("/modelText"):
                    self.server.requests.append((body, self.headers.get("X-Natsum-Workspace")))
                    status, value = (400, None) if self.server.fail else (200, {"text": "fix: update fixture source", "selection": selection})
                else:
                    status, value = 404, None
                raw = json.dumps({"value": value} if status == 200 else {"error": {"message": "Synthetic text failure"}}).encode()
                self.send_response(status); self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw))); self.end_headers(); self.wfile.write(raw)
        peer = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Peer)
        peer.requests, peer.fail = [], False
        thread = threading.Thread(target=peer.serve_forever, daemon=True); thread.start()
        self.addCleanup(peer.server_close); self.addCleanup(peer.shutdown)
        self.worker.close()
        self.worker = LocalFeatures(str(self.work), self.root / "private", f"http://127.0.0.1:{peer.server_port}")
        self.addCleanup(self.worker.close)
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Natsum Fixture")
        self.git("config", "user.email", "fixture@example.invalid")
        source = self.work / "source.txt"
        source.write_text("first fixture\n")
        self.git("add", "source.txt"); self.git("commit", "-qm", "Fixture baseline")
        source.write_text("changed fixture\n")
        result = self.call("git", "generateCommitMessage", {"workspacePath": str(self.work)})
        self.assertEqual(result["message"], "fix: update fixture source")
        self.assertEqual(peer.requests[0][0]["selection"], selection)
        self.assertEqual(peer.requests[0][0]["querySource"], "git_commit_message")
        self.assertIn("changed fixture", peer.requests[0][0]["prompt"])
        from urllib.parse import unquote
        self.assertEqual(unquote(peer.requests[0][1]), str(self.work))
        peer.fail = True
        with self.assertRaises(ModelError):
            self.call("git", "generateCommitMessage", {"workspacePath": str(self.work)})
        self.assertEqual(len(peer.requests), 2)


if __name__ == "__main__":
    unittest.main()
