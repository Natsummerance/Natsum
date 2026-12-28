"""Translate a private native loop to the exact endpoint selected in Gloom."""
import json

from native_usage import context_weights
from omlx import ModelError
from tool_wire import CHAT, MESSAGES, RESPONSES

from .catalog import Catalog, invalid
from .request import translate
from .stream import generate


OPENAI = "openai-chat-completions"
RESPONSE = "openai-responses"
ANTHROPIC = "anthropic-messages"
GOOGLE = "google-generative-ai"
INTERACTIONS = "google-interactions"

# The first entry is the native request format for cross-protocol providers.
# The remaining entries pass unmodified through their original SDKs.
NATIVE = {
    "claude": (ANTHROPIC,),
    "codex": (RESPONSE,),
    "loop": (OPENAI,),
    "zcode": (OPENAI, RESPONSE, ANTHROPIC),
    "opencode": (OPENAI, RESPONSE, ANTHROPIC, GOOGLE, INTERACTIONS),
    "pi": (OPENAI, RESPONSE, ANTHROPIC, GOOGLE),
    "dsh": (OPENAI, RESPONSE, ANTHROPIC, GOOGLE),
}


def runtime_protocol(active):
    target = getattr(active, "model_api_type", None)
    protocols = NATIVE.get(active.executor)
    if target and protocols and target not in protocols:
        return protocols[0]
    return target


def uses_personal(active):
    return getattr(getattr(active, "model_bridge", None), "personal_registry", False) is True


def estimated_count(handler, payload):
    # Anthropic SDKs probe count_tokens even for providers without a counting
    # endpoint. Use the same explicit estimate as Gloom; never bill a generation.
    raw = json.dumps({"input_tokens": sum(context_weights(payload))}).encode()
    handler.send_response(200)
    handler.send_header("Content-Type", "application/json")
    handler.send_header("X-Natsum-Token-Method", "estimated")
    handler.send_header("Content-Length", str(len(raw)))
    handler.end_headers()
    handler.wfile.write(raw)


class Translation:
    def __init__(self, path, payload, active):
        self.path = path
        self.model = payload["model"]
        self.stream = bool(payload.get("stream"))
        self.catalog = Catalog(path, payload)
        self.memory = vars(active).setdefault("_provider_replay", {})
        self.url, self.body = translate(path, payload, active.model_api_type, self.catalog, self.memory)

    def forward(self, handler, response, observer, active):
        observer.sse = "text/event-stream" in response.getheader("Content-Type", "").lower()
        sent = False
        try:
            for chunk in generate(self, response, observer, active):
                if not sent:
                    handler.send_response(200)
                    handler.send_header("Content-Type", "text/event-stream; charset=utf-8" if self.stream
                                        else "application/json; charset=utf-8")
                    handler.send_header("Cache-Control", "no-store")
                    handler.send_header("Connection", "close")
                    handler.end_headers()
                    handler.close_connection = True
                    sent = True
                handler.wfile.write(chunk)
                handler.wfile.flush()
            return sent and not active.cancelled.is_set()
        except (ModelError, ValueError, TypeError, KeyError, AttributeError, IndexError) as exc:
            error = exc if isinstance(exc, ModelError) else ModelError(
                502, "provider_stream", "模型 API 的回复无法转换，请检查协议与模型")
            if not sent:
                raise error from None
            handler.server.issue = error.message
            detail = {"type": "api_error", "message": error.message}
            if self.path == CHAT:
                raw = "data: " + json.dumps({"error": detail})
            else:
                raw = "event: error\ndata: " + json.dumps({"type": "error", "error": detail,
                                                           "message": error.message})
            handler.wfile.write((raw + "\n\n").encode())
            return False


def adaptation(active, path, payload):
    if not uses_personal(active):
        return None
    target = active.model_api_type
    source = {CHAT: OPENAI, MESSAGES: ANTHROPIC, RESPONSES: RESPONSE}.get(path)
    if not source or source == target:
        return None
    try:
        return Translation(path, payload, active)
    except (TypeError, KeyError, ValueError, AttributeError, IndexError):
        invalid("模型 API 无法转换本轮请求")
