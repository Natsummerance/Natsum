"""Real local MCP transport must preserve native descriptors and content blocks."""
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest

from kernel_mcp import NativeMcp
from mcp_bridge import McpBridge, NODE

ROOT = Path(__file__).resolve().parents[2]


class NativeMcpContent(unittest.TestCase):
    def test_native_schemas_annotations_and_multimodal_results_survive(self):
        with tempfile.TemporaryDirectory(prefix="natsum-mcp-content-") as temporary:
            work = Path(temporary).resolve()
            script = work / "fixture.mjs"
            script.write_text("""
import {exampleServer} from %s;
import {sdk} from %s;
const {StdioServerTransport}=sdk('server/stdio');
await exampleServer([{tool:{name:'multimodal',title:'Native content',description:'Fixture only',
inputSchema:{type:'object',properties:{},additionalProperties:false},
outputSchema:{type:'object',properties:{ok:{type:'boolean'}},required:['ok']},
annotations:{readOnlyHint:true,destructiveHint:false},_meta:{fixture:'descriptor'}},
call:()=>({isError:false,structuredContent:{ok:true},_meta:{fixture:'result'},content:[
{type:'text',text:'fixture text',annotations:{audience:['assistant']}},
{type:'image',mimeType:'image/png',data:'iVBORw0KGgo='},
{type:'audio',mimeType:'audio/wav',data:'AQID'},
{type:'resource_link',name:'fixture link',uri:'https://example.invalid/fixture'},
{type:'resource',resource:{uri:'fixture://document',mimeType:'text/plain',text:'fixture resource'}}]})}]).connect(new StdioServerTransport());
""" % (json.dumps((ROOT / "backend/natsum-mcp/demo.mjs").as_uri()), json.dumps((ROOT / "backend/natsum-mcp/sdk.mjs").as_uri())), encoding="utf-8")
            config = work / "mcp.json"
            config.write_text(json.dumps({"mcpServers": {"fixture": {"command": NODE, "args": [str(script)]}}}), encoding="utf-8")
            bridge = McpBridge(str(work), config_path=config)
            self.addCleanup(bridge.close)
            definition = next(row for row in bridge.manage({"op": "status"})["servers"] if row["id"] == "fixture")
            bridge.manage({"op": "enable", "server": "fixture", "digest": definition["digest"]})
            native = NativeMcp(bridge, SimpleNamespace(cancelled=threading.Event()))
            tools = native.rpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})["result"]["tools"]
            tool = next(row for row in tools if row["name"] == "mcp__fixture__multimodal")
            self.assertEqual(tool["title"], "Native content")
            self.assertEqual(tool["outputSchema"]["required"], ["ok"])
            self.assertTrue(tool["annotations"]["readOnlyHint"])
            self.assertEqual(tool["_meta"], {"fixture": "descriptor"})
            result = native.rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": tool["name"], "arguments": {}}})["result"]
            self.assertEqual([row["type"] for row in result["content"]], ["text", "image", "audio", "resource_link", "resource"])
            self.assertEqual(result["content"][1]["data"], "iVBORw0KGgo=")
            self.assertEqual(result["content"][0]["annotations"], {"audience": ["assistant"]})
            self.assertEqual(result["structuredContent"], {"ok": True})
            self.assertEqual(result["_meta"], {"fixture": "result"})
            legacy = bridge.call(tool["name"], {})
            self.assertTrue(all(row["type"] == "text" for row in legacy["content"]))


if __name__ == "__main__":
    unittest.main()
