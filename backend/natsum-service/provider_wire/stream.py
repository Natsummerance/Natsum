"""One-pass SSE translation. Account usage against the actual upstream frames."""
import json
from uuid import uuid4

from native_usage import normalize
from omlx import ModelError
from tool_wire import CHAT, MESSAGES, RESPONSES, Round

from .output import ChatOutput, Output, dump


MAX_EVENT = 16 * 1024 * 1024


def events(response, observer, active):
    if "text/event-stream" not in response.getheader("Content-Type", "").lower():
        raw = response.read(MAX_EVENT + 1)
        if len(raw) > MAX_EVENT:
            raise ValueError("oversized response")
        observer.data(raw)
        yield "json", json.loads(raw)
        return
    data, name, total = [], "", 0
    while not active.cancelled.is_set():
        raw = response.readline(MAX_EVENT + 1)
        total += len(raw)
        if total > MAX_EVENT:
            raise ValueError("oversized event")
        observer.data(raw)
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif line.startswith("event:"):
            name = line[6:].strip()
        elif not line:
            if data:
                body = "\n".join(data)
                if body == "[DONE]":
                    yield "done", {}
                    return
                yield name, json.loads(body)
            data, name, total = [], "", 0
        if not raw:
            return


def whole(path, obj):
    """A number of compatible providers always send a single JSON document."""
    if path == CHAT:
        for choice in obj.get("choices", []):
            choice["delta"] = choice.get("message") or choice.get("delta") or {}
            for i, call in enumerate(choice["delta"].get("tool_calls") or []):
                call.setdefault("index", i)
        yield obj
    elif path == MESSAGES:
        yield {"type": "message_start", "message": obj}
        for i, block in enumerate(obj.get("content", [])):
            yield {"type": "content_block_start", "index": i, "content_block": block}
        yield {"type": "message_delta", "delta": {"stop_reason": obj.get("stop_reason")}}
        yield {"type": "message_stop"}
    elif path == RESPONSES:
        yield {"type": "response." + obj.get("status", "completed"), "response": obj}
    elif path == "/v1beta/interactions":
        yield {"event_type": "interaction.completed", "interaction": obj}
    else:
        yield obj


class Replay:
    """Opaque signed data for the next upstream tool reply. Never expose it in the UI."""
    def __init__(self):
        self.blocks = {}
        self.signatures = {}
        self.responses = []
        self.steps = {}
        self.calls = 0

    def capture(self, chunk):
        kind = chunk.get("type") or chunk.get("event_type")
        index, delta = chunk.get("index", 0), chunk.get("delta") or {}
        if kind == "content_block_start":
            block = chunk.get("content_block", {})
            if block.get("type") in ("thinking", "redacted_thinking"):
                self.blocks[index] = block.copy()
        elif kind == "content_block_delta" and index in self.blocks:
            block = self.blocks[index]
            for k in ("signature", "thinking"):
                if k in delta:
                    block[k] = block.get(k, "") + delta[k]
        elif kind == "response.output_item.done" and chunk.get("item", {}).get("type") == "reasoning":
            self.responses.append(chunk["item"])
        elif kind == "response.completed" and not self.responses:
            self.responses = [item for item in chunk["response"].get("output", []) if item.get("type") == "reasoning"]
        elif kind == "step.delta" and delta.get("type") == "thought_signature":
            self.steps[index] = {"type": "thought", "signature": delta["signature"]}
        elif kind == "interaction.completed" and not self.steps:
            for i, step in enumerate(chunk["interaction"].get("steps", [])):
                if step.get("type") == "thought":
                    self.steps[i] = step
        for candidate in chunk.get("candidates", []):
            for part in candidate.get("content", {}).get("parts", []):
                if part.get("functionCall"):
                    if sig := part.get("thoughtSignature"):
                        self.signatures[self.calls] = sig
                    self.calls += 1

    def save(self, memory, turn, calls):
        for i, call in enumerate(calls):
            keep = {}
            if not i:
                if turn.thinking and turn.path == CHAT:
                    keep["chat"] = turn.thinking
                if self.blocks:
                    keep["anth"] = list(self.blocks.values())
                if self.steps:
                    keep["steps"] = list(self.steps.values())
                if self.responses:
                    keep["responses"] = self.responses
            if i in self.signatures:
                keep["google"] = self.signatures[i]
            if keep:
                memory[call["id"]] = keep


def usage(turn):
    raw = {**turn.usage, **normalize(turn.raw_usage, turn.path)}
    info = {name: raw[name] for name in ("prompt_tokens", "completion_tokens", "total_tokens") if name in raw}
    if "cached_tokens" in raw:
        info["prompt_tokens_details"] = {"cached_tokens": raw["cached_tokens"]}
    if "reasoning_tokens" in raw:
        info["completion_tokens_details"] = {"reasoning_tokens": raw["reasoning_tokens"]}
    return info


def collect(turn, chunk):
    kind = chunk.get("type") or chunk.get("event_type")
    if chunk.get("error") or kind in ("error", "response.failed", "interaction.failed"):
        raise ModelError(502, "provider_error", "供应商中断了生成")
    previous = len(turn.text)
    for _ in turn.capture(chunk):
        pass
    if kind == "content_block_start":
        block = chunk.get("content_block", {})
        if block.get("type") == "text":
            turn.text += block.get("text", "")
    elif kind == "response.refusal.delta":
        turn.text += chunk.get("delta", "")
    elif kind in ("response.completed", "interaction.completed") and not turn.text:
        result = chunk.get("response") or chunk["interaction"]
        for row in result.get("output", result.get("steps", result.get("outputs", []))):
            if row.get("type") in ("message", "model_output"):
                turn.text += "".join(p["text"] for p in row.get("content", []) if p.get("text"))
            elif row.get("type") == "text":
                turn.text += row.get("text", "")
    if turn.path == CHAT and turn.finish_reason:
        turn.finished = True
    return turn.text[previous:]


def generate(request, response, observer, active):
    source = request.path
    target = request.url.split("?", 1)[0]
    ident = uuid4().hex
    encoder = (ChatOutput(request.model, ident) if source == CHAT else
               Output(source == MESSAGES, request.model, ident))
    turn = Round(target)
    replay = Replay()
    streaming = request.stream
    if streaming:
        yield from encoder.start()
    for name, obj in events(response, observer, active):
        if name == "done":
            if target == CHAT and (turn.text or turn.parts):
                turn.finished = True
            break
        if name and name != "json" and not (obj.get("type") or obj.get("event_type")):
            obj["type"] = name
        for chunk in whole(target, obj) if name == "json" else (obj,):
            replay.capture(chunk)
            text = collect(turn, chunk)
            if text:
                for frame in encoder.delta({"content": text}):
                    if streaming:
                        yield frame
    if active.cancelled.is_set():
        return
    if not turn.finished:
        raise ModelError(502, "partial_turn", "供应商响应中断，未执行不完整的工具调用")
    if turn.finish_reason in ("content_filter", "SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT"):
        raise ModelError(422, "provider_blocked", "供应商未返回可用内容")
    if turn.incomplete or turn.finish_reason in ("length", "max_tokens", "MAX_TOKENS"):
        encoder.finish = "length"
    else:
        calls = turn.calls()
        encoder.calls = request.catalog.restore(calls)
        replay.save(request.memory, turn, calls)
        if not calls and not encoder.text:
            raise ModelError(502, "empty_response", "供应商返回了空回复")
    encoder.usage = usage(turn)
    for frame in encoder.end():
        if streaming:
            yield frame
    if not streaming:
        yield dump(encoder.obj).encode()
