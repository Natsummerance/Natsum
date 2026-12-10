"""Official native initialization/control without inference, then the same actor's turn."""
import json
import os
import queue
import signal
import subprocess
import threading
import time

from test_native_harness import NativeHarness


class NativeControls(NativeHarness):
    def exercise(self, kernel, repeat=False):
        self.prepare(kernel)
        data = self.native_data
        data["runtime"]["operation"] = "initialize"
        data["requestId"] = "initialize-fixture"
        process = subprocess.Popen(self.native_command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True, cwd=self.work,
                                   env={**self.native_env, "NATSUM_NATIVE_ACTOR": "1"}, start_new_session=True)
        output, errors = queue.Queue(), []
        def stdout():
            for line in process.stdout:
                try: output.put(json.loads(line))
                except ValueError: pass
        def stderr():
            for line in process.stderr: errors.append(line)
        threads = [threading.Thread(target=stdout, daemon=True), threading.Thread(target=stderr, daemon=True)]
        for thread in threads: thread.start()
        def close():
            if process.poll() is None:
                try:
                    process.stdin.write('{"kind":"shutdown"}\n'); process.stdin.flush(); process.wait(timeout=4)
                except (OSError, subprocess.TimeoutExpired):
                    os.killpg(process.pid, signal.SIGTERM)
                    try: process.wait(timeout=3)
                    except subprocess.TimeoutExpired: os.killpg(process.pid, signal.SIGKILL); process.wait()
            for thread in threads: thread.join(timeout=2)
            for pipe in (process.stdin, process.stdout, process.stderr): pipe.close()
        self.addCleanup(close)
        def send(message):
            process.stdin.write(json.dumps(message) + "\n"); process.stdin.flush()
        def until(predicate, timeout=30):
            end = time.monotonic() + timeout
            frames = []
            while time.monotonic() < end:
                try: frame = output.get(timeout=.1)
                except queue.Empty:
                    if process.poll() is not None: break
                    continue
                frames.append(frame)
                if predicate(frame): return frames
            self.fail((kernel, frames[-6:], "".join(errors)[-1000:]))
        send(data)
        frames = until(lambda row: row["kind"] == "actor_ready")
        self.assertFalse(any(row["kind"] == "error" for row in frames), frames[-5:])
        self.assertTrue(any(row["kind"] == "done" for row in frames))
        native_id = next(row["sessionId"] for row in frames if row["kind"] == "native_session")
        self.assertFalse([path for path, _ in self.server.calls if path.split("?")[0].endswith(("/messages", "/chat/completions", "/responses"))])
        method, params = {
            "codex": ("thread/read", {"threadId": native_id, "includeTurns": False}),
            "claude": ("initializationResult", {}),
            "dsh": ("session/working-directory/get", {"sessionId": native_id}),
            "opencode": ("session/set_config_option", {"sessionId": native_id, "configId": "mode", "value": "build"}),
            "loop": ("runtime/status", {}),
            "pi": ("get_state", {}),
            "zcode": ("session/read", {"sessionId": native_id}),
        }[kernel]
        send({"kind": "native_request", "id": "control-fixture", "method": method, "params": params})
        result = until(lambda row: row["kind"] == "native_response" and row["id"] == "control-fixture")[-1]
        self.assertNotIn("error", result, result)
        self.assertIn("result", result)
        send({"kind": "native_request", "id": "invalid-fixture", "method": "__natsum_unknown__"})
        rejected = until(lambda row: row["kind"] == "native_response" and row["id"] == "invalid-fixture")[-1]
        self.assertIn("error", rejected)
        del data["runtime"]["operation"]
        data["requestId"] = "prompt-fixture"
        send(data)
        turn = until(lambda row: row["kind"] == "actor_ready")
        self.assertTrue(any(row["kind"] == "done" for row in turn), turn[-5:])
        self.assertIn("fixed native response", "".join(row.get("text", "") for row in turn if row["kind"] == "text"))


if __name__ == "__main__":
    import unittest
    unittest.main()
