"""Explicit, loopback-only oMLX bridge. No model is loaded by this module."""
from __future__ import annotations

import http.client
import json
import re
import socket
import threading
from pathlib import Path

MAX_METADATA = 8 * 1024 * 1024
MAX_SSE_LINE = 2 * 1024 * 1024
MAX_MESSAGES = 512
MAX_REQUEST_IDS = 10000

# 思考档位的序数表：钳制不受支持的档位时按此就近取舍。
_EFFORT_ORDER = ("minimal", "low", "medium", "high", "xhigh", "max")


def _clamp_effort(effort, efforts, default=None):
    """把请求档位钳制到模型支持的档位：序数就近（取不超过请求档的最高支持档，
    请求低于全部支持档时取最低支持档）；档位未知或请求为空时回退模型默认档。"""
    if not efforts:
        return effort
    if effort in efforts:
        return effort

    def rank(value):
        try:
            return _EFFORT_ORDER.index(value)
        except ValueError:
            return None

    wanted = rank(effort)
    ranked = sorted(((score, value) for value in efforts if (score := rank(value)) is not None),
                    key=lambda item: item[0])
    if not ranked:
        return default if default in efforts else efforts[0]
    if wanted is None:
        return default if default in efforts else ranked[0][1]
    below = [value for score, value in ranked if score <= wanted]
    return below[-1] if below else ranked[0][1]


class ModelError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def load_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ModelError(503, "backend_unavailable", "本地模型服务配置不可用") from exc
    if not isinstance(value, dict):
        raise ModelError(503, "backend_unavailable", "本地模型服务配置无效")
    return value


class ActiveRequest:
    def __init__(self) -> None:
        self.cancelled = threading.Event()
        self.lock = threading.Lock()
        self.connection: http.client.HTTPConnection | None = None
        self.socket: socket.socket | None = None
        self.agent = None
        self.children = set()

    def add_child(self, child):
        with self.lock:
            if self.cancelled.is_set():
                child.cancel()
            else:
                self.children.add(child)

    def remove_child(self, child):
        with self.lock:
            self.children.discard(child)

    def bind(self, connection: http.client.HTTPConnection) -> None:
        with self.lock:
            if self.cancelled.is_set():
                raise ModelError(409, "cancelled", "请求已取消")
            self.connection = connection
            self.socket = connection.sock

    def cancel(self) -> None:
        self.cancelled.set()
        with self.lock:
            for child in self.children:
                child.cancel()
            if self.socket is not None:
                try:
                    self.socket.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass


class OmlxBridge:
    def __init__(self, port: int, settings: str, catalog: str, policy: str):
        if not 1 <= port <= 65535:
            raise ValueError("oMLX port must be between 1 and 65535")
        self.port = port
        self.service_name = "omlx"
        self.settings, self.catalog, self.policy = Path(settings), Path(catalog), Path(policy)
        self.lock = threading.Lock()
        self.active: dict[str, ActiveRequest] = {}
        self.seen: set[str] = set()

    def endpoint(self,active=None):
        if active is not None and hasattr(active,"service_endpoint"):return active.service_endpoint
        from local_services import endpoint
        return endpoint(self.service_name,self.port if self.service_name=="omlx" else None)

    def connection(self,timeout=10,active=None):
        from local_services import connection
        return connection(self.endpoint(active),timeout)

    def request_path(self,path,active=None):
        return self.endpoint(active)["prefix"] + path

    def _headers(self,active=None) -> dict[str, str]:
        if active is not None and hasattr(active,"service_headers"):return active.service_headers
        from local_services import settings as service_settings
        cfg=service_settings()
        file=cfg.get(self.service_name+"Settings") or (self.settings if self.service_name=="omlx" else None)
        settings=load_json(Path(file)) if file else {}
        auth = settings.get("auth") or {}
        key = auth.get("api_key") if isinstance(auth, dict) else None
        if cfg.get(self.service_name+"ApiKeyEnv"):
            import os
            key=os.environ.get(cfg[self.service_name+"ApiKeyEnv"])
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if key:
            if not isinstance(key, str) or "\n" in key or "\r" in key:
                raise ModelError(503, "backend_unavailable", "本地模型服务认证配置无效")
            headers["Authorization"] = "Bearer " + key
        return headers

    def _get(self, path: str) -> dict:
        connection = self.connection(timeout=5)
        try:
            connection.request("GET", self.request_path(path), headers=self._headers())
            response = connection.getresponse()
            if response.status != 200:
                raise ModelError(503, "backend_unavailable", "本地模型服务状态不可用")
            payload = response.read(MAX_METADATA + 1)
            if len(payload) > MAX_METADATA:
                raise ModelError(503, "backend_unavailable", "本地模型服务状态过大")
            result = json.loads(payload)
            if not isinstance(result, dict):
                raise ModelError(503, "backend_unavailable", "本地模型服务状态格式无效")
            return result
        except (OSError, ValueError, http.client.HTTPException) as exc:
            raise ModelError(503, "backend_unavailable", "无法连接本地模型服务") from exc
        finally:
            connection.close()

    def splash_models(self):
        public=self._get("/v1/models")
        status=self._get("/status")
        ready=status.get("ready") is True
        result=[]
        for row in public.get("data",[]):
            if not isinstance(row,dict) or not isinstance(row.get("id"),str):continue
            reasoning=row.get("reasoning") or {}
            efforts=[e for e in reasoning.get("efforts",[]) if isinstance(e,str) and e!="none"]
            item={"id":row["id"],"name":row.get("name") or row["id"],"provider":"oMLX",
                  "service":"splash","baseUrl":self.endpoint()["url"],"engine":"Splash",
                  "loaded":ready,"loading":status.get("recovering") is True,
                  "efforts":efforts,"defaultEffort":reasoning.get("default") if reasoning.get("default") in efforts else None}
            context=row.get("context_length") or row.get("max_model_len")
            if (status.get("capabilities") or {}).get("vision") is True:
                item["inputFormats"]=["text","image"]
            if type(context) is int and context>0:item["contextWindow"]=context
            maximum=row.get("max_tokens") or (status.get("capabilities") or {}).get("max_output_tokens")
            if type(maximum) is int and maximum>0:item["maxOutputTokens"]=maximum
            result.append(item)
        return result

    def models(self) -> list[dict]:
        if self.service_name=="splash":return self.splash_models()
        admin = self._get("/admin/api/models")
        public = self._get("/v1/models")
        from local_services import settings as service_settings
        cfg=service_settings()
        catalog = load_json(Path(cfg.get("modelCatalog") or self.catalog))
        policy = load_json(Path(cfg.get("modelPolicy") or self.policy))
        rows = admin.get("models")
        advertised = public.get("data")
        if not isinstance(rows, list) or not isinstance(advertised, list):
            raise ModelError(503, "backend_unavailable", "本地模型服务状态格式无效")
        by_id = {x.get("id"): x for x in rows if isinstance(x, dict) and isinstance(x.get("id"), str)}
        public_ids = {x.get("id") for x in advertised if isinstance(x, dict) and isinstance(x.get("id"), str)}
        policy_rows = policy.get("models", [])
        policy_by_id = {x.get("id"): x for x in policy_rows if isinstance(x, dict)} if isinstance(policy_rows, list) else {}
        result = []
        configured_models = catalog.get("models", [])
        if catalog.get("discover") is True:
            configured_models = [{"service": "omlx", "model_id": mid} for mid in by_id if mid in public_ids]
        for configured in configured_models:
            if not isinstance(configured, dict) or configured.get("service") != "omlx":
                continue
            model_id = configured.get("model_id")
            model = by_id.get(model_id)
            if not model or model_id not in public_ids:
                continue
            settings = model.get("settings") if isinstance(model.get("settings"), dict) else {}
            efforts = model.get("reasoning_efforts")
            efforts = [e for e in efforts if isinstance(e, str) and e != "none"] if isinstance(efforts, list) else []
            configured_default = policy_by_id.get(model_id, {}).get("default_effort")
            mapped_default = configured.get("thinking_levels", {}).get(configured_default, configured_default) if isinstance(configured.get("thinking_levels"), dict) else configured_default
            default = mapped_default if mapped_default in efforts else None
            item = {
                "service":"omlx", "baseUrl":self.endpoint()["url"],
                "id": model_id, "name": configured.get("title") or model_id,
                "provider": "oMLX", "efforts": efforts, "defaultEffort": default,
                "loaded": model.get("loaded") is True, "loading": model.get("is_loading") is True,
                "engine": settings.get("external_engine") or "oMLX",
                "tools": "unknown", "toolExecution": False,
            }
            # Read the running engine's metadata. A model family may ship both
            # text-only and VLM variants, including a disabled image encoder.
            if (model.get("engine_type", model.get("model_type")) == "vlm"
                    and not settings.get("skip_vision_encoder") and not model.get("skip_vision_encoder")):
                item["inputFormats"] = ["text", "image"]
            acceleration = {"configuredEngine": settings.get("external_engine") or "oMLX", "engineVersion": None}
            for source, target in (("dflash_enabled", "dflashEnabled"), ("mtp_enabled", "mtpEnabled")):
                if isinstance(settings.get(source), bool):
                    acceleration[target] = settings[source]
            draft = settings.get("dflash_draft_model")
            if isinstance(draft, str):
                acceleration["draftConfigured"] = bool(draft)
            for source, target in (("dflash_block_size", "dflashBlockSize"), ("mtp_fixed_depth", "mtpDepth"), ("splash_max_memory_gb", "splashMemoryGB")):
                value = settings.get(source)
                if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
                    acceleration[target] = value
            for source, target in (("dflash_verify_mode", "dflashVerifyMode"), ("splash_kv_format", "kvFormat")):
                value = settings.get(source)
                if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]{1,32}", value):
                    acceleration[target] = value
            concurrent = model.get("configured_concurrency")
            if isinstance(concurrent, int) and not isinstance(concurrent, bool) and concurrent > 0:
                acceleration["configuredConcurrency"] = concurrent
            item["acceleration"] = acceleration
            context = settings.get("max_context_window") or model.get("model_context_length")
            if isinstance(context, int) and not isinstance(context, bool) and context > 0:
                item["contextWindow"] = context
            output = settings.get("max_tokens")
            if isinstance(output, int) and not isinstance(output, bool) and output > 0:
                item["maxOutputTokens"] = output
            hard_output=model.get("hardMaxOutputTokens")
            if type(hard_output) is int and hard_output > 0:item["hardMaxOutputTokens"]=hard_output
            result.append(item)
        return result

    def begin(self, params: dict, *, route=None) -> tuple[ActiveRequest, dict]:
        if set(params) - {"model", "effort", "messages", "requestId", "maxOutputTokens"}:
            raise ModelError(400, "invalid_request", "不支持的聊天参数")
        request_id, model_id, effort, messages = (params.get(k) for k in ("requestId", "model", "effort", "messages"))
        if not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", request_id):
            raise ModelError(400, "invalid_request", "requestId 格式无效")
        if not isinstance(model_id, str) or (effort is not None and not isinstance(effort,str)):
            raise ModelError(400, "invalid_request", "必须指定模型和思考档位")
        if not isinstance(messages, list) or not 1 <= len(messages) <= MAX_MESSAGES:
            raise ModelError(400, "invalid_request", "消息列表无效")
        for message in messages:
            if (not isinstance(message, dict) or set(message) != {"role", "content"}
                    or message.get("role") not in ("system", "user", "assistant") or not isinstance(message.get("content"), str)):
                raise ModelError(400, "invalid_request", "仅支持 system、user 和 assistant 文本消息")
        model = next((item for item in self.models() if item["id"] == model_id), None)
        if model is None:
            raise ModelError(404, "model_unavailable", "所选模型未在本机清单中可用")
        from pi_config import apply_client_policy
        if getattr(self, 'apply_pi_policy', True):
            model=apply_client_policy([model])[0]
        if not model["loaded"] or model["loading"]:
            raise ModelError(409, "model_not_loaded", "所选模型尚未驻留；请先使用模型管理器手动加载")
        # 不受支持的思考档位不再 400：钳制到模型支持的最近档位（序数就近），
        # 无档位信息的模型清空档位。设置页的显式选择仍在 service.py 校验报错。
        if model["efforts"]:
            if effort == "none":
                raise ModelError(400, "invalid_effort", "此模型不支持关闭思考，请从可用档位中选择")
            effort=_clamp_effort(effort, model["efforts"], model.get("defaultEffort"))
        else:
            effort=None
        payload = {"model": model_id, "messages": messages, "stream": True,
                   "reasoning_effort": effort, "stream_options": {"include_usage": True}}
        if "maxOutputTokens" in params:
            output = params["maxOutputTokens"]
            limit = model.get("maxOutputTokens")
            if not isinstance(output, int) or isinstance(output, bool) or output < 1 or not isinstance(limit, int) or output > limit:
                raise ModelError(400, "invalid_request", "输出 token 上限超出本机配置或不可确认")
            payload["max_tokens"] = output
        if effort is None:payload.pop("reasoning_effort",None)
        active = ActiveRequest()
        active.service_endpoint=self.endpoint()
        active.service_headers=self._headers()
        active.executor = route(model) if route else "pi"
        active.model_limits = {k: model[k] for k in ("maxOutputTokens", "contextWindow", "backendContextWindow", "backendDefaultOutputTokens", "hardMaxOutputTokens") if k in model}
        if isinstance(model.get("inputFormats"), list) and "image" in model["inputFormats"]:
            active.model_limits["supportsImage"] = True
        with self.lock:
            if request_id in self.seen:
                raise ModelError(409, "duplicate_request", "requestId 已使用，不会重复执行")
            if len(self.seen) >= MAX_REQUEST_IDS:
                raise ModelError(503, "request_capacity", "本次服务会话的请求 ID 容量已满")
            self.seen.add(request_id)
            self.active[request_id] = active
        return active, payload

    def cancel(self, params: dict) -> dict:
        request_id = params.get("requestId")
        if set(params) != {"requestId"} or not isinstance(request_id, str):
            raise ModelError(400, "invalid_request", "需要 requestId")
        with self.lock:
            active = self.active.get(request_id)
        if active is None:
            raise ModelError(404, "request_not_active", "请求不存在或已结束")
        active.cancel()
        return {"requestId": request_id, "accepted": True, "confirmed": False}

    def finish(self, request_id: str, active: ActiveRequest) -> None:
        with self.lock:
            if self.active.get(request_id) is active:
                self.active.pop(request_id, None)

    def stream(self, request_id: str, active: ActiveRequest, payload: dict):
        if active.agent:
            try:
                yield from active.agent.rounds("/v1/chat/completions", payload)
            except ModelError as exc:
                yield {"kind": "error", "message": exc.message}
            except (ValueError, OSError, TypeError, KeyError, http.client.HTTPException):
                yield {"kind": "error", "message": "模型工具流已中断，未重放请求"}
            finally:
                self.finish(request_id, active)
            return
        connection = self.connection(timeout=120,active=active)
        try:
            connection.connect()
            active.bind(connection)
            connection.request("POST", self.request_path("/v1/chat/completions",active), body=json.dumps(payload, ensure_ascii=False).encode("utf-8"), headers=self._headers(active))
            if active.cancelled.is_set():
                raise ModelError(409, "cancelled", "请求已取消")
            response = connection.getresponse()
            if response.status != 200:
                raise ModelError(502, "backend_error", "本地模型服务拒绝了请求")
            data_lines: list[str] = []
            while not active.cancelled.is_set():
                line = response.readline(MAX_SSE_LINE + 1)
                if len(line) > MAX_SSE_LINE:
                    raise ModelError(502, "backend_error", "模型输出帧过大")
                if not line:
                    raise ModelError(502, "stream_interrupted", "模型流在完成前中断")
                text = line.decode("utf-8", errors="strict").rstrip("\r\n")
                if text.startswith("data:"):
                    data_lines.append(text[5:].lstrip(" "))
                elif not text and data_lines:
                    raw = "\n".join(data_lines)
                    data_lines.clear()
                    if raw == "[DONE]":
                        yield {"kind": "done"}
                        return
                    chunk = json.loads(raw)
                    if not isinstance(chunk, dict):
                        raise ModelError(502, "backend_error", "模型输出格式无效")
                    if isinstance(chunk.get("error"), (str, dict)):
                        raise ModelError(502, "backend_error", "模型流返回错误")
                    for choice in chunk.get("choices", []):
                        delta = choice.get("delta", {}) if isinstance(choice, dict) else {}
                        if not isinstance(delta, dict):
                            continue
                        for field, kind in (("reasoning_content", "reasoning"), ("content", "text")):
                            if isinstance(delta.get(field), str) and delta[field]:
                                yield {"kind": kind, "text": delta[field]}
                    if isinstance(chunk.get("usage"), dict):
                        yield {"kind": "usage", "scope": "turn", "usage": chunk["usage"]}
            raise ModelError(409, "cancelled", "请求已取消")
        except ModelError as error:
            yield {"kind": "error", "message": error.message}
        except (OSError, ValueError, http.client.HTTPException):
            yield {"kind": "error", "message": "请求已取消" if active.cancelled.is_set() else "本地模型流连接中断"}
        finally:
            connection.close()
            self.finish(request_id, active)
