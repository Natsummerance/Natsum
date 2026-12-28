"""Exercise native and translated paths for seven kernels and five provider APIs."""
from io import BytesIO
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/natsum-service"))
from native_usage import UsageObserver
from omlx import ModelError
from provider_models import ProviderModels
from provider_wire import (ANTHROPIC, GOOGLE, INTERACTIONS, NATIVE, OPENAI, RESPONSE, adaptation,
                           runtime_protocol)
from provider_wire.stream import generate
from tool_wire import CHAT, MESSAGES, RESPONSES, Round
from workspace_model import wire_body


class Response(BytesIO):
    def __init__(self, events):
        super().__init__(b"".join(b"data: " + json.dumps(e).encode() + b"\n\n" for e in events))

    def getheader(self, key, default=""):
        return "text/event-stream"


def response(target, name):
    if target == INTERACTIONS:
        return [
            dict(event_type="step.start", index=0, step=dict(type="thought")),
            dict(event_type="step.delta", index=0, delta=dict(type="thought_signature", signature="proof")),
            dict(event_type="step.stop", index=0),
            dict(event_type="step.start", index=1, step=dict(type="function_call", name=name, id="call1")),
            dict(event_type="step.delta", index=1, delta=dict(type="arguments_delta", arguments='{"q":"海"}')),
            dict(event_type="step.stop", index=1),
            dict(event_type="interaction.completed", interaction=dict(status="requires_action"))]
    if target == GOOGLE:
        return [dict(candidates=[dict(content=dict(parts=[dict(thoughtSignature="proof",
            functionCall=dict(name=name, id="call1", args={"q": "海"}))]), finishReason="STOP")])]
    if target == OPENAI:
        return [dict(choices=[dict(delta=dict(reasoning_content="proof", tool_calls=[
            dict(index=0, id="call1", function=dict(name=name, arguments='{"q":'))]))]),
                dict(choices=[dict(delta=dict(tool_calls=[dict(index=0, function=dict(arguments='"海"}'))]),
                                   finish_reason="tool_calls")])]
    if target == ANTHROPIC:
        return [dict(type="content_block_start", index=0, content_block=dict(type="thinking", thinking="")),
                dict(type="content_block_delta", index=0, delta=dict(type="signature_delta", signature="proof")),
                dict(type="content_block_start", index=1,
                     content_block=dict(type="tool_use", name=name, id="call1", input={})),
                dict(type="content_block_delta", index=1,
                     delta=dict(type="input_json_delta", partial_json='{"q":"海"}')),
                dict(type="message_delta", delta=dict(stop_reason="tool_use")), dict(type="message_stop")]
    return [dict(type="response.output_item.done", output_index=0,
                 item=dict(type="reasoning", id="r", encrypted_content="proof")),
            dict(type="response.output_item.done", output_index=1,
                 item=dict(type="function_call", name=name, call_id="call1", arguments='{"q":"海"}')),
            dict(type="response.completed", response={"output": []})]


def active(kernel, target):
    return SimpleNamespace(executor=kernel, model_bridge=ProviderModels(None), model_api_type=target,
                           cancelled=threading.Event())


def run(state, request, events):
    records = []
    observer = UsageObserver(request.url, "text/event-stream", records.append)
    return b"".join(generate(request, Response(events), observer, state))


class Wire(unittest.TestCase):
    def test_native_routes_and_translated_tools(self):
        messages = [{"role": "system", "content": "instruction"}, {"role": "user", "content": "test"}]
        tools = [{"name": "lookup", "inputSchema": {"type": "object"}}]
        count = 0
        for kernel, formats in NATIVE.items():
            for target in (ANTHROPIC, GOOGLE, INTERACTIONS, OPENAI, RESPONSE):
                with self.subTest(kernel=kernel, target=target):
                    count += 1
                    state = active(kernel, target)
                    source = runtime_protocol(state)
                    path, body = wire_body(source, "model", messages, tools, 3600)
                    conversion = adaptation(state, path, body)
                    if target in formats:
                        self.assertIsNone(conversion)
                        self.assertEqual(source, target)
                        continue
                    self.assertIsNotNone(conversion)
                    self.assertIn("instruction", json.dumps(conversion.body))
                    raw = run(state, conversion, response(target, "lookup"))
                    self.assertNotIn(b"proof", raw)
                    turn = Round(path)
                    for row in raw.splitlines():
                        if row == b"data: [DONE]":
                            turn.finished = True
                        elif row.startswith(b"data: "):
                            list(turn.capture(json.loads(row[6:])))
                    call, = turn.calls()
                    self.assertEqual(call["id"], "call1")
                    self.assertEqual(json.loads(call["arguments"]), {"q": "海"})
                    follow = [*messages,
                              dict(role="assistant", content="", toolCalls=[
                                   dict(id="call1", name="lookup", input={"q": "海"})]),
                              dict(role="tool", content="answer", toolCallId="call1", toolName="lookup")]
                    next_body = wire_body(source, "model", follow, tools, 3600)[1]
                    sent = json.dumps(adaptation(state, path, next_body).body)
                    self.assertIn("proof", sent)
                    self.assertIn("answer", sent)
                    self.assertNotIn("proof", json.dumps(adaptation(active(kernel, target), path, next_body).body))
        self.assertEqual(count, 35)

    def test_codex_namespace_and_grammar(self):
        state = active("codex", OPENAI)
        payload = {"model": "testing", "input": "read", "stream": False, "tools": [
            {"type": "namespace", "name": "plugin", "tools": [{"type": "function", "name": "read"}]},
            {"type": "custom", "name": "patch", "format": {"definition": "raw string"}}]}
        request = adaptation(state, RESPONSES, payload)
        result = json.loads(run(state, request, response(OPENAI, "plugin__read")))
        self.assertEqual(result["output"][0]["namespace"], "plugin")
        self.assertEqual(result["output"][0]["name"], "read")
        events = [dict(choices=[dict(delta=dict(tool_calls=[
            dict(index=0, id="call1", function=dict(name="patch", arguments='{"input":"text"}'))]),
            finish_reason="tool_calls")])]
        item = json.loads(run(state, request, events))["output"][0]
        self.assertEqual((item["type"], item["input"]), ("custom_tool_call", "text"))

    def test_invalid_calls_never_become_actionable(self):
        state = active("claude", OPENAI)
        conversion = adaptation(state, MESSAGES, {"model": "m", "messages": [{"role": "user", "content": "q"}],
                                "tools": [{"name": "read", "input_schema": {}}]})
        for stream in (response(OPENAI, "unlisted"), response(OPENAI, "read")[:-1]):
            with self.assertRaises(ModelError):
                run(state, conversion, stream)

    def test_endpoint_paths_and_query(self):
        for base, path in [("https://test.invalid", "/v1/chat/completions"),
                           ("https://test.invalid/api/v4?region=west", "/api/v4/chat/completions?region=west"),
                           ("https://test.invalid/v1/", "/v1/chat/completions"),
                           ("https://test.invalid/llm/chat/completions", "/llm/chat/completions")]:
            api = dict(type=OPENAI, baseUrl=base)
            auth = ProviderModels(None, {"providerConfig": {"api": api}})
            self.assertEqual(auth.request_path(CHAT), path)


if __name__ == "__main__":
    unittest.main()
