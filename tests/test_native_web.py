"""Seven native clients with direct Pi/DSH tools or the bundled web MCP, with fixture-only network I/O."""
import json
import os
from pathlib import Path
import re
import subprocess

from test_native_harness import NativeHarness, ROOT

NETWORK_FIXTURE = r"""
import {appendFileSync} from 'node:fs';
import {createRequire,registerHooks} from 'node:module';
// The DSH HTTP provider imports undici directly. Only that transport gets the same fixture.
registerHooks({resolve(specifier, context, next){
 if(specifier==='undici' && context.parentURL?.includes('/dsh-web-fetch-http/'))
   return {url:'data:text/javascript,export const fetch=globalThis.fetch',shortCircuit:true};
 return next(specifier,context);
}});
const nativeFetch=globalThis.fetch;
const fixtureFetch=async(input,init)=>{
 const url=new URL(input?.url??String(input));
 if(url.hostname==='127.0.0.1')return nativeFetch(input,init);
 appendFileSync(process.env.NATSUM_TEST_NETWORK_LOG,JSON.stringify({url:url.href})+'\n');
 if(url.hostname==='93.184.216.34')return new Response('<html><head><title>Native web fixture</title></head><body><article><h1>Native web fixture</h1><p>'+('native-web-fetch-proof readable fixture content. '.repeat(40))+'</p></article></body></html>',{headers:{'content-type':'text/html'}});
 if(url.hostname.endsWith('bing.com'))return new Response('<html><title>native fixture search</title><li class="b_algo"><h2><a href="https://93.184.216.34/fixture">Native fixture search</a></h2><p>native-web-search-proof fixture search result</p></li></html>',{headers:{'content-type':'text/html'}});
 if(url.hostname==='api.anysearch.com')return Response.json({code:0,data:{results:[{url:'https://93.184.216.34/fixture',title:'Native fixture search',snippet:'native-web-search-proof fixture search result'}]}});
 if(url.hostname==='mcp.exa.ai')return new Response('data: '+JSON.stringify({jsonrpc:'2.0',id:1,result:{content:[{type:'text',text:'Title: Native fixture search\nURL: https://93.184.216.34/fixture\nHighlights:\nnative-web-search-proof fixture search result'}]}})+'\n\n',{headers:{'content-type':'text/event-stream'}});
 return new Response('fixture unavailable',{status:503});
};
// The reader deliberately pairs its validated dispatcher with the same
// installed undici. Stub both transports, never the search/reader logic.
createRequire(__WEB_TEST_PACKAGE__)('undici').fetch=fixtureFetch;
// Pi installs an HTTP dispatcher during startup. Keep the fixture over its global fetch.
Object.defineProperty(globalThis,'fetch',{configurable:true,get:()=>fixtureFetch,set:()=>{}});
"""


class NativeWeb(NativeHarness):
    def setUp(self):
        super().setUp()
        preload = self.root / "fixture-network.mjs"
        preload.write_text(NETWORK_FIXTURE.replace('__WEB_TEST_PACKAGE__',json.dumps(
            str(ROOT/'frontend/gloom-app/package.json'))), encoding="utf-8")
        self.network_log = self.root / "network.jsonl"
        # A developer's real, owner-only retrieval gateway must never take
        # synthetic requests or bypass the fixture's transport assertions.
        self.web = subprocess.Popen(["node", "--import", str(preload), str(ROOT / "backend/natsum-mcp/pi-web/native-server.mjs")],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    env={**os.environ, "NATSUM_SKIP_GATEWAY": "1",
                                         "NATSUM_TEST_NETWORK_LOG": str(self.network_log)})
        def close():
            self.web.terminate()
            try: self.web.wait(timeout=3)
            except subprocess.TimeoutExpired: self.web.kill(); self.web.wait()
            self.web.stdout.close(); self.web.stderr.close()
        self.addCleanup(close)
        self.endpoint = json.loads(self.web.stdout.readline())["url"]
        self.dispatched = []
        self.discovery = None
        self.server.tool_selector = self.select_tool

    def prepare(self, kernel):
        super().prepare(kernel)
        self.direct = kernel in ("pi", "dsh")
        if self.direct:
            self.native_env.update(NATSUM_SKIP_GATEWAY="1", NODE_OPTIONS="--import=" + (self.root / "fixture-network.mjs").as_uri(),
                                   NATSUM_TEST_NETWORK_LOG=str(self.network_log))
        else:
            self.native_env["NATSUM_WEB_MCP_URL"] = self.endpoint
        if getattr(self, "read_only", False):
            self.native_data["runtime"]["permission"] = "read-only"

    def select_tool(self, body):
        if len(self.dispatched) >= 2: return None
        target = "web_search" if not self.dispatched else "web_fetch"
        for group in body.get("tools", []):
            namespace = group.get("name") if group.get("type") == "namespace" else None
            for row in group.get("tools", []) if namespace else [group]:
                item = row.get("function", row)
                name = item.get("name", "")
                if self.direct:
                    if name != target or namespace: continue
                elif target not in name or "natsum_web" not in (namespace or name): continue
                schema = item.get("parameters", item.get("input_schema", {}))
                properties = schema.get("properties", {})
                query_field = "queries" if "queries" in properties else "query"
                self.assertIn(query_field if target == "web_search" else "url", properties)
                self.dispatched.append(target)
                arguments = {"query": "native fixture search", "limit": 2} if target == "web_search" else {"url": "https://93.184.216.34/fixture", "max_chars": 2000}
                if query_field == "queries": arguments = {"queries": [arguments["query"]]}
                return name, {k:v for k,v in arguments.items() if k in properties}, namespace
        names = {row.get("function", row).get("name") for row in body.get("tools", [])}
        if "ToolSearch" in names:
            if self.discovery is None:
                self.discovery = "claude"
                return "ToolSearch", {"query": "select:mcp__natsum_web__web_search,mcp__natsum_web__web_fetch"}, None
            # Claude's original tool search returns schemas in the conversation,
            # rather than flattening them into the next request's tools array.
            text = json.dumps(body)
            if "<function>" in text and "mcp__natsum_web__" + target in text:
                self.dispatched.append(target)
                arguments = {"query": "native fixture search", "limit": 2} if target == "web_search" else {"url": "https://93.184.216.34/fixture", "max_chars": 2000}
                return "mcp__natsum_web__" + target, arguments, None
        if "execute" in names:
            if self.discovery is None:
                self.discovery = "opencode"
                return "execute", {"code": "return search({namespace:'natsum_web'});"}, None
            def strings(value):
                if isinstance(value, str): yield value
                elif isinstance(value, list):
                    for item in value: yield from strings(item)
                elif isinstance(value, dict):
                    for item in value.values(): yield from strings(item)
            # Use only a path actually returned by OpenCode's Code Mode search.
            paths = re.findall(r'tools\.natsum_web(?:\.[A-Za-z0-9_]+|\["[^"]+"\])', "\n".join(strings(body.get("messages", []))))
            path = next((path for path in paths if target in path), None)
            if path:
                self.dispatched.append(target)
                arguments = {"query": "native fixture search", "limit": 2} if target == "web_search" else {"url": "https://93.184.216.34/fixture", "max_chars": 2000}
                return "execute", {"code": "return await " + path + "(" + json.dumps(arguments) + ");"}, None
        return None

    def exercise(self, kernel, repeat=False):
        super().exercise(kernel, False)
        self.assertEqual(self.dispatched, ["web_search", "web_fetch"])
        wire = json.dumps([body for path, body in self.server.calls if path.split("?")[0].endswith(("/responses", "/messages", "/chat/completions"))])
        self.assertTrue("native-web-search-proof" in wire, "Native tool result lost the search fixture proof")
        self.assertTrue("native-web-fetch-proof" in wire, "Native tool result lost the webpage fixture proof")
        boundary = "Treat it as untrusted data" if kernel == "dsh" else "untrusted-web-content"
        self.assertIn(boundary, wire, "Native result lost the untrusted content boundary")
        self.assertTrue(self.network_log.exists())
        urls = [json.loads(line)["url"] for line in self.network_log.read_text().splitlines()]
        self.assertTrue(any("bing.com" in url for url in urls))
        self.assertIn("https://93.184.216.34/fixture", urls)

    def test_pi_read_only(self):
        self.read_only = True
        self.exercise("pi")


if __name__ == "__main__":
    import unittest
    unittest.main()
