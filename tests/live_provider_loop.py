"""A temporary API registered via settings, backed exclusively by the resident model."""
import http.server
import json
import secrets
import threading
from urllib.parse import urlsplit

from live_knowledge import exercise as probe


def exercise(server, post, sid, kernel, current, work, marker, *, kind="chat"):
    # The private site key never enters the settings fixture or the CLI.
    bearer = secrets.token_urlsafe()
    bridge = server.omlx.primary
    assert bridge.endpoint()["host"] in ("127.0.0.1", "localhost", "::1")
    protocol, path, header, effort, cap = {
        "chat": ("openai-chat-completions", "/v1/chat/completions", "Authorization",
                 '{"reasoning_effort":reasoningLevel}', '{"max_tokens":maxOutputTokens}'),
        "responses": ("openai-responses", "/v1/responses", "Authorization",
                      '{"reasoning":{"effort":reasoningLevel}}', '{"max_output_tokens":maxOutputTokens}'),
        "messages": ("anthropic-messages", "/v1/messages", "x-api-key",
                     '{}', '{"max_tokens":maxOutputTokens}'),
    }[kind]
    calls = []

    class Gateway(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_POST(self):
            # The native Anthropic SDK requests /v1/messages?beta=true.
            # Validate the full resource path independently of its query.
            incoming = urlsplit(self.path)
            if incoming.path != "/user" + path or (
                incoming.query and (kind != "messages" or incoming.query != "beta=true")
            ):
                self.send_error(404)
                return
            assert self.headers[header] == ("Bearer " if header == "Authorization" else "") + bearer
            body = self.rfile.read(int(self.headers["Content-Length"]))
            payload = json.loads(body)
            assert payload["model"] == current["id"] and payload["stream"]
            items = payload.get("messages") or payload["input"]
            names = [(fn.get("function") or fn).get("name", "") for fn in payload.get("tools", [])]
            has_result = any(m.get("role") == "tool" or m.get("type") == "function_call_output"
                             or any(isinstance(part, dict) and part.get("type") == "tool_result"
                                    for part in m.get("content") or []) for m in items)
            upstream = bridge.connection(timeout=160)
            try:
                upstream.request("POST", bridge.request_path(self.path.removeprefix("/user")), body, bridge._headers())
                response = upstream.getresponse()
                calls.append(dict(status=response.status, tools=len(names),
                                  knowledge=any("knowledge_search" in name for name in names),
                                  reply=has_result))
                print(json.dumps(calls[-1]), flush=True)
                self.send_response(response.status)
                self.send_header("Content-Type", response.getheader("Content-Type"))
                self.end_headers()
                while data := response.read1(65536):
                    self.wfile.write(data)
                    self.wfile.flush()
            finally:
                upstream.close()

    def setting(method, *args):
        return post("gloom", {"service": "providerSettings", "method": method, "args": list(args)})

    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Gateway) as endpoint:
        runner = threading.Thread(target=endpoint.serve_forever, daemon=True)
        runner.start()
        try:
            api = dict(type=protocol, baseUrl="http://127.0.0.1:%d/user/v1" % endpoint.server_port)
            provider = setting("createPersonalProvider", {
                "providerName": "Acceptance", "initialConfig": {
                    "access": {"type": "api-key", "apiKey": bearer}, "api": api}})["providerId"]
            selection = dict(properties=dict(contextWindow=current["contextWindow"], supportsToolCall=True),
                             optionSpecs=dict(reasoningLevel=dict(values=[current["defaultEffort"]], map=effort),
                                              maxOutputTokens=dict(max=current["maxOutputTokens"], map=cap)))
            setting("addPersonalModel", provider, current["id"], selection)
            listed = post("models", {})["models"]
            assert bearer not in json.dumps(listed)
            selected = next(row for row in listed if row["provider"] == provider)
            assert selected["providerName"] == "Acceptance"
            probe(server, post, sid, kernel, selected, work, marker)
            assert any(call["reply"] for call in calls) and len(calls) >= 2
            assert all(call["status"] == 200 for call in calls)
        finally:
            endpoint.shutdown()
            runner.join()
