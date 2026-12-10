"""Real SDK round trips against isolated, deterministic processes, with no model."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import time
import unittest

from mcp_bridge import McpBridge, MCP, NODE, DEMO
from omlx import ModelError


class McpTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="natsum-mcp-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / ".natsum/mcp.json"
        self.path.parent.mkdir()
        self.mcp = McpBridge(self.root)
        self.addCleanup(self.mcp.close)

    def config(self, value):
        self.path.write_text(json.dumps({"mcpServers":{"local":value}}))

    def status(self, server=DEMO):
        return next(s for s in self.mcp.manage({"op":"status"})["servers"] if s["id"] == server)

    def change(self, op, item):
        self.mcp.manage({"op":op,"server":item["id"],"digest":item["digest"]})

    def test_stdio_tool_and_disabled_default(self):
        self.assertEqual(self.mcp.tools(), [])
        demo = self.status()
        self.assertFalse(demo["enabled"])
        with self.assertRaises(ModelError):
            self.mcp.manage({"op":"enable","server":DEMO,"digest":demo["digest"],"command":"ignored"})
        self.change("enable", demo)
        self.change("refresh", demo)
        tools = self.mcp.tools()
        self.assertEqual([t["function"]["name"] for t in tools], ["mcp__natsum-demo__add", "mcp__natsum-demo__echo"])
        with self.assertRaisesRegex(ModelError, "参数"):
            self.mcp.call(tools[0]["function"]["name"], {"a":1,"b":"wrong"})
        result = self.mcp.call("mcp__natsum-demo__add",{"a":19,"b":12})
        self.assertEqual(result, {"content":[{"type":"text","text":"31"}],"isError":False,"structuredContent":{"sum":31}})
        self.assertEqual(self.mcp.call("mcp__natsum-demo__echo",{"text":"本机"})["content"][0]["text"], "本机")
        prior = self.mcp.binding("mcp__natsum-demo__add")[1]
        child = self.mcp.workers[DEMO].proc
        self.change("disable", demo)
        self.assertIsNotNone(child.poll())
        self.assertEqual(self.mcp.tools(), [])
        self.change("enable", demo)
        with self.assertRaises(ModelError) as error:
            self.mcp.call("mcp__natsum-demo__add", {"a":1, "b":2}, approved_worker=prior)
        self.assertEqual(error.exception.code, "mcp_stale")


    def test_pinned_config_and_transport_boundaries(self):
        for unsupported in ({"url":"http://example.invalid:8000/mcp"}, {"command":"node"}, {"url":"https://localhost:8080/mcp"},
                            {"url":"http://127.0.0.1:8000/mcp?hidden=value"}, {"command":NODE,"env":{"HOME":"other"}}):
            self.config(unsupported)
            self.assertIn("configError",self.mcp.manage({"op":"status"}))
        cmd = {"command":NODE, "args":[str(MCP/"fixture.mjs")]}
        self.config(cmd)
        first = self.status("local")
        self.assertFalse(first["enabled"])
        self.change("enable",first)
        self.assertNotIn("private",[t["originalName"] for t in self.status("local")["tools"]])
        self.config({**cmd, "tools":["echo"]})
        self.assertEqual(self.mcp.tools(),[])
        with self.assertRaises(ModelError):
            self.change("enable",first)
        self.change("enable",self.status("local"))
        self.assertEqual([t["originalName"] for t in self.status("local")["tools"]],["echo"])
        self.path.rename(self.root / "other.json")
        os.symlink(self.root / "other.json",self.path)
        self.assertIn("configError",self.mcp.manage({"op":"status"}))
        self.assertFalse(self.mcp.tools())

    def test_http_and_cancellation(self):
        server = subprocess.Popen([NODE,str(MCP/"fixture.mjs"),"--http"],stdout=subprocess.PIPE,
            cwd=self.root,env={"HOME":str(self.root),"PATH":"/usr/bin:/bin"},text=True)
        self.addCleanup(server.stdout.close)
        self.addCleanup(server.wait,timeout=3)
        self.addCleanup(server.terminate)
        port = int(server.stdout.readline())
        self.config({"url":f"http://127.0.0.1:{port}/mcp","tools":["echo","slow"]})
        self.change("enable",self.status("local"))
        result = self.mcp.call("mcp__local__echo", {"text":"HTTP"})
        self.assertEqual(result["content"][0]["text"],"HTTP")
        event = threading.Event()
        timer = threading.Timer(0.25,event.set)
        timer.start()
        self.addCleanup(timer.cancel)
        before = time.monotonic()
        with self.assertRaises(ModelError) as caught:
            self.mcp.call("mcp__local__slow", {}, cancelled=event)
        self.assertEqual(caught.exception.code,"mcp_cancelled")
        self.assertLess(time.monotonic()-before,4)
        self.assertFalse(self.status("local")["enabled"])

    def test_no_retry_timeout(self):
        self.config({"command":NODE, "args":[str(MCP/"fixture.mjs")], "timeoutMs":1500})
        self.change("enable",self.status("local"))
        with self.assertRaises(ModelError) as caught:
            self.mcp.call("mcp__local__slow",{})
        self.assertEqual(caught.exception.code,"mcp_timeout")
        self.assertFalse(self.status("local")["enabled"])


if __name__ == "__main__":
    unittest.main()
