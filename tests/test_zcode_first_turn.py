"""Exercise the first ZCode model request with a slow, session-owned MCP handshake."""
from http.server import ThreadingHTTPServer
import secrets
import threading
import time
import unittest

import test_permissions_019 as approvals


class SlowHost(approvals.HostEndpoint):
    def do_POST(self):
        if not self.server.started.is_set():
            self.server.started.set()
            time.sleep(0.85)
        super().do_POST()


class FirstTurn(unittest.TestCase):
    def test_first_request_has_workspace_exception_tool(self):
        with approvals.isolated("zcode", "workspace-write") as (owner, fixture):
            events, offers = [], []
            target = fixture.root / "approved.txt"

            def answer(event):
                events.append(event["kind"])
                if event["kind"] == "approval":
                    host.active.agent.server.approvals.respond(
                        dict(id=event["id"], requestId="parent", allow=True))

            def select(body):
                if not body.get("tools"):
                    return
                names = [item.get("function", item).get("name", "") for item in body["tools"]]
                host_tool = next((name for name in names if name.endswith("request_file_change")), None)
                offers.append(host_tool)
                if len(offers) == 1 and host_tool:
                    return host_tool, dict(action="write", path=str(target), content="approved"), None

            with ThreadingHTTPServer(("127.0.0.1", 0), SlowHost) as host:
                host.started = threading.Event()
                host.host = f"127.0.0.1:{host.server_port}"
                host.kernel_path = "/kernel/" + secrets.token_hex(16)
                host.kernel = approvals.file_host(fixture.native_data["runtime"], answer)
                host.active = host.kernel.active
                fixture.native_env["NATSUM_KERNEL_MCP_URL"] = "http://" + host.host + host.kernel_path
                fixture.server.tool_selector = select
                thread = threading.Thread(target=host.serve_forever, daemon=True)
                thread.start()
                try:
                    owner.complete()
                finally:
                    host.shutdown()
                    thread.join(timeout=3)
            self.assertTrue(host.started.is_set())
            self.assertTrue(offers and offers[0], "tool registered too late for the first model request")
            self.assertEqual(events, ["approval", "approval_end"])
            self.assertFalse(approvals.requests(fixture))
            self.assertEqual(target.read_text(), "approved")


if __name__ == "__main__":
    unittest.main()
