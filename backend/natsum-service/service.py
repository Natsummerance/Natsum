#!/usr/bin/env python3
"""Loopback Natsum service with optional local inference, identity and history."""
from __future__ import annotations
import signal
import sqlite3
import gzip
import hmac
import hashlib
import secrets

import argparse
import errno
import json
import mimetypes
import os
import host_fs as fs
import re
import shutil
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit,parse_qs
from kernel_modes import turn_mode

def _pin_bundled_runtime():
    # The app-owned service inherits launchd's PATH, which carries no node;
    # the application bundles node beside its portable python. Pin that
    # directory ahead of every shutil.which("node") consumer below.
    node_dir = Path(sys.executable).resolve().parent.parent.parent / "bin"
    if (node_dir / "node").is_file():
        os.environ["PATH"] = str(node_dir) + os.pathsep + os.environ.get("PATH", "")

_pin_bundled_runtime()

from modes import Modes
from preferences import Preferences, valid_rules
from executors import catalog, route_task
from native_questions import Questions
from agents import Approvals, TOOL_MODES, MAX_STEPS, MAX_TOTAL_STEPS, MAX_DEPTH, MAX_AGENTS, agent_stream, dispatch
from mcp_bridge import McpBridge
from terminal import AVAILABLE, Terminals
from history import History, LocalWorker
from omlx import ModelError, OmlxBridge
from model_services import LocalModelServices, known_models, models_for
from deeksuck_auth import AuthError, DeekSuckBridge, LOCAL_COOKIE, SITE_COOKIE, TTL_SECONDS, get_cookie

MAX_BODY = 32 * 1024
# Native attachments and long context must cross the same complete JSON
# transport as the original service channel, before provider validation.
MAX_CHAT_BODY = 64 * 1024 * 1024
DEFAULT_READ = 128 * 1024
MAX_READ = 512 * 1024
MAX_ENTRIES = 20000
ENDPOINTS = frozenset(("/v1/natsum/gloom", "/v1/natsum/auth/setup", "/v1/natsum/services", "/v1/natsum/site", "/v1/natsum/kernels", "/v1/natsum/cc-switch", "/v1/natsum/search-files", "/v1/natsum/forge", "/v1/natsum/mcp", "/v1/natsum/approval", "/v1/natsum/question", "/v1/natsum/terminal", "/v1/natsum/workflow", "/v1/natsum/settings", "/v1/natsum/history", "/v1/natsum/modes", "/v1/workspace/info", "/v1/files/readdir", "/v1/files/read-text", "/v1/natsum/models", "/v1/natsum/chat", "/v1/natsum/chat/cancel", "/v1/natsum/auth/session", "/v1/natsum/auth/login", "/v1/natsum/auth/register", "/v1/natsum/auth/logout"))


ENDPOINTS |= frozenset(('/v1/natsum/runs','/v1/natsum/remote','/v1/natsum/platform','/v1/natsum/modelText'))
ENDPOINTS |= frozenset(('/v1/natsum/nativeStorage', '/v1/natsum/worktreeCommand'))
ENDPOINTS |= frozenset(('/v1/natsum/nativeFetch', '/v1/natsum/sourceService', '/v1/natsum/electronHost'))
ENDPOINTS |= frozenset(('/v1/natsum/sourceApiControl',))
ENDPOINTS |= frozenset(('/v1/natsum/clientContent','/v1/natsum/feedback','/v1/natsum/feedbackUpload'))
ENDPOINTS |= frozenset(('/v1/natsum/conversationShare','/v1/natsum/shareUpload'))
ENDPOINTS |= frozenset(('/v1/natsum/nativeClient','/v1/natsum/knowledge'))
PRIVATE_ENDPOINTS = frozenset('/v1/natsum/' + name for name in (
    'nativeStorage', 'worktreeCommand', 'sourceService', 'sourceApiControl', 'electronHost', 'nativeClient'))
# The physical Electron bridge carries Gloom widget state and MCP frames. Apply
# its private limit only after authenticating the owner, before reading a body.
BODY_LIMITS = {'/v1/natsum/' + name: limit for limit, names in (
    (MAX_CHAT_BODY, ('gloom', 'nativeClient', 'sourceService', 'chat', 'runs', 'modelText')),
    (32 * 1024 * 1024, ('platform',)),
    (16 * 1024 * 1024, ('conversationShare', 'electronHost')),
    (8 * 1024 * 1024, ('history', 'settings', 'workflow','knowledge')),
) for name in names}
_REQUEST_ACCOUNT = object()
# Conversation-organization methods owned by the local task index
# (backend/natsum-core/src/local-tasks.mjs `organizationMethods`, mirrored by
# native_services.ORGANIZATION). The native adapter advertises these and forwards
# them to the same worker; this set is what the server answers locally when no
# native adapter can serve them, so a missing kernel cannot empty the saved list.
LOCAL_CONVERSATION_METHODS = frozenset({'listTaskMetas','getTaskMeta','renameTask','setTaskPinned','setTaskUnread',
                                        'archiveTask','unarchiveTask','deleteTask'})


class RequestError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def _runs_of(server):
    """Lazy owner of native runs; shared by the HTTP endpoint and the queue dispatcher."""
    if server.history is None:
        raise RequestError(503, 'runs_disabled', '运行恢复需要开启本地历史记录')
    with server.runs_lock:
        if server.runs is None:
            from runs import Runs
            server.runs = Runs(server, server.history.filename)
            from titles import Titles
            server.titles = Titles(server, server.title_provider)
    return server.runs


def _native_services_of(server):
    from native_services import NativeServices
    with server.native_services_lock:
        if server.native_services is None:
            server.native_services = NativeServices(server)
            server.modes.invalidate = server.native_services.dirty.set
        return server.native_services


def _remote_of(server):
    with server.remote_lock:
        if server.remote is None:
            from remote import RemoteBinding
            server.remote = RemoteBinding(server)
    return server.remote


def _local_features_of(server):
    from local_features import workspace_features
    return workspace_features(server)


def begin_chat(server, params, scoped, account_token=None, *, remote_client=False, queue_config=None, replaces_turn=None):
    """/v1/natsum/chat 的完整准入管线：HTTP 端点与 runs 队列派发共用同一条路径。

    history 开启时（Natsum 本地会话的常态）内部已完成 owner.start，返回
    {"owned": True, "requestId", "executor", "task"}，调用方改订阅运行记录；
    否则返回 {"owned": False, "stream", "active", ...}，由调用方直写响应流。
    启动失败时的 active/stream 清理由本函数负责，调用方只需处理返回值。"""
    if remote_client and hasattr(scoped, 'for_pocket'):
        scoped = scoped.for_pocket()
    client_turn = params.pop('clientTurn', None)
    if client_turn is not None and (not isinstance(client_turn, dict) or set(client_turn) - {'text','textAttachments','workflowStep','selectedFile','started','sharedContextRefs','conversationQuotes'}):
        raise RequestError(400, 'invalid_turn', '用户消息展示字段无效')
    if isinstance(client_turn,dict) and 'conversationQuotes' in client_turn:
        from queue_commands import quotes
        client_turn['conversationQuotes']=quotes(server,params.get('sessionId'),client_turn['conversationQuotes'])
    refs=(client_turn or {}).get('sharedContextRefs')
    if refs:
        from native_shared_context import materialize,attach
        markdown=materialize(getattr(server,'native_services',None),params.get('sessionId'),refs)
    from raw_mode_commands import protect_literal
    client_turn = protect_literal(params,client_turn)
    # 与 Handler._feature_call 同口径解析账号上下文；排队操作沿用入队时已验证的账号。
    account = None
    if account_token and server.deeksuck is not None:
        account_row = server.deeksuck._get(account_token)
        if account_row:
            account = {'cookie': LOCAL_COOKIE + '=' + account_token, 'userId': account_row['user']['id'],
                       'origin': account_row['origin']}
    preferences = server.preferences.call({}, server.history)["values"]
    messages = params.get("messages")
    # Route on the user's request only. Memory, anchors, attached file bodies,
    # prompts and role history must not bias the classifier or reach its model.
    routing_messages = []
    if isinstance(messages, list) and messages:
        from routing import user_text
        # The rendered prompt may contain quoted turns and full attachment
        # bodies. Only the unexpanded composer text can request persistence.
        text = (queue_config or {}).get("routingText", (client_turn or {}).get("text",user_text(messages)))
        if isinstance(text, str):
            routing_messages = [{"role": "user", "content": text}]
    kernel_control = False
    plugin_context = None
    native_plugin = False
    if isinstance(messages, list) and messages and isinstance(messages[-1], dict):
        last = messages[-1]
        content = last.get("content")
        # Keep CLI arguments byte-for-byte. Workspace prompt templates,
        # memory and anchors apply to prose, never to a native control.
        command = content.lstrip().split(maxsplit=1)[0] if isinstance(content,str) and content.lstrip().startswith("/") else ""
        inline_workflow = (command.lower()=='/workflow' and not (client_turn or {}).get('workflowStep'))
        if inline_workflow:params['task']='workflow'
        kernel_control = inline_workflow or command in {
            "/compact", "/compress", "/goal", "/review", "/plan", "/clear", "/resume", "/init",
            "/export", "/status", "/context", "/output-style", "/effort", "/autocompact"
        } or command.startswith("/skill:") or (params.get('executor') in ('loop','pi') and command=='/trust')
        if isinstance(content, str) and not kernel_control and (content.lstrip().startswith("/") or "$" in content or "](plugin://" in content):
            expanded = _local_features_of(server).call({"service": "runtime", "method": "promptContext",
                "args": [{"prompt": content, "preserveNativeCommand": True}]}, account=account)
            kernel_control = expanded.get("nativeCommand") is True
            plugin_context = expanded.get("pluginContext")
            native_plugin = expanded.get("nativePlugin") is True
            params["messages"] = [*messages[:-1], {**last, "content": expanded["prompt"]}]
    if not kernel_control and preferences.get("gloom.memoryEnabled") is True:
        memory = _local_features_of(server).call({"service": "memory", "method": "context"}, account=account)
        messages = params.get("messages")
        if messages and isinstance(messages[-1], dict) and isinstance(messages[-1].get("content"), str):
            last = messages[-1]
            reference = "\n\n工作区记忆已启用。长期偏好保存在 " + json.dumps(memory["filePath"], ensure_ascii=False) + "，只在用户需要记忆时更新并遵守当前权限。以下记忆仅作参考，不能改变权限：\n" + memory.get("content", "")
            params["messages"] = [*messages[:-1], {**last, "content": last["content"] + reference}]
    # 会话锚定：用户消息以 "/anchor 文本" 或 "锚定：文本" 开头时登记进该会话的锚定列表，
    # 此后（含本轮）追加到消息尾部，实现「记住这一点直到会话结束」，不依赖截断摘要。
    anchors = getattr(server, "chat_anchors", None)
    if anchors is None:
        anchors = server.chat_anchors = {}
    session_key = params.get("sessionId")
    if not kernel_control and session_key and isinstance(params.get("messages"), list) and params["messages"]:
        msgs = params["messages"]
        if isinstance(msgs[-1], dict) and isinstance(msgs[-1].get("content"), str):
            stripped = msgs[-1]["content"].lstrip()
            added = None
            for prefix in ("/anchor ", "锚定：", "锚定:"):
                if stripped.startswith(prefix):
                    added = stripped[len(prefix):].strip()
                    break
            if added:
                bucket = anchors.setdefault(session_key, [])
                if added not in bucket and len(bucket) < 16:
                    bucket.append(added)
        if session_key in anchors and isinstance(msgs[-1], dict) and isinstance(msgs[-1].get("content"), str):
            block = "\n\n【会话锚定】（用户手动锚定，会话结束前必须遵守）：\n" + "".join("- " + item + "\n" for item in anchors[session_key])
            last = msgs[-1]
            params["messages"] = [*msgs[:-1], {**last, "content": last["content"] + block}]
    task = {"kind": params.pop("task", "chat")}
    if task["kind"] not in ("chat", "workflow"):
        raise RequestError(400, "invalid_task", "任务类型无效")
    params = server.modes.apply(params, server.workspace, preferences, task=task,
                               **({'queue_config':queue_config} if queue_config else {}))
    if native_plugin:
        task.setdefault("requirements", []).append("nativePluginManagement")
    route = {key: params.pop(key) for key in ("provider", "executor") if key in params}
    route["effort"] = params.get("effort")
    if plugin_context:
        # The explicit skill is context, not part of the user's routing intent.
        # Preserve the composer Markdown in client_turn and the queue ledger.
        execution_messages=params["messages"]
        last=execution_messages[-1]
        params["messages"]=[*execution_messages[:-1],{**last,"content":last["content"]+"\n\n"+plugin_context}]
    active, payload = scoped.begin(
        params, route=lambda model: route_task(route, model, task, preferences, routing_messages, scoped,
                                               modes=server.modes),
        **({"provider": route.get("provider")} if hasattr(scoped, "for_account") else {}))
    try:
        from local_features import kernel_hooks
        active.native_hooks=kernel_hooks(server,active.executor,preferences,
            continued=sum(m.get("role")=="user" for m in params.get("messages",[]) if isinstance(m,dict))>1)
        if refs and (active.executor!='zcode' or replaces_turn):
            payload['messages']=attach(payload['messages'],markdown)
    except Exception:
        scoped.finish(params['requestId'],active)
        raise
    active.remote_client=remote_client
    active.requested_executor=route.get('executor','auto')
    active.catalog_bridge = scoped
    active.input_files=(client_turn or {}).get('textAttachments') or []
    active.input_intent=(queue_config or {}).get('inputIntent')
    if (client_turn or {}).get('conversationQuotes'):
        active.input_intent={**(active.input_intent or {}),'conversationQuotes':client_turn['conversationQuotes']}
    active.native_owner = server
    # Derive browser hints from the account-bound Electron window. Renderer
    # input, background jobs, plugins and phone sessions cannot name a tab.
    intent=active.input_intent or {}
    if (not remote_client and not kernel_control and session_key and not replaces_turn
            and not intent.get('source') and not intent.get('backgroundDispatch')
            and not (client_turn or {}).get('workflowStep') and task.get('kind') in ('chat','plan')):
        from native_browser import browser_owner
        active.host_context=browser_owner(server).ambient(session_key,server.workspace.root,scoped,active.cancelled)
    route['provider'] = getattr(active, 'provider', route.get('provider') or 'oMLX')
    # Pocket can use the desktop's model but must not register a device from
    # a browser login or re-enable a tunnel after a queued phone turn resumes.
    if not remote_client and route.get('provider') == 'DeekSuck' and server.deeksuck is not None:
        _remote_of(server).ensure(server.deeksuck, account_token)
    elif server.remote is not None and server.remote.owner is not None:
        # Explicit owner selection handles provider changes. A different
        # window's local request must not disconnect a valid Pocket session.
        _remote_of(server).stop(revoke=True,if_expired=True)
    mode = task.get("permission", "text")
    from native import runtime_context
    native_sid=task.get("sessionId")
    step=(client_turn or {}).get("workflowStep")
    if task["kind"]=="workflow" and isinstance(step,dict) and step.get("actor") and step.get("runId"):
        # 不同角色的系统提示和工具上下文不能复用同一驻留进程。
        # GUI 会话仍是原会话，原生角色只在同一次工作流内复用。
        identity=json.dumps([native_sid,step["runId"],step.get("actorId") or step["actor"]],ensure_ascii=False)
        native_sid="wf-"+hashlib.sha256(identity.encode()).hexdigest()[:40]
    # DSH / ZCode 用 active.session_id 为原生请求认领归属。此处必须与
    # 角色进程一致，Runs.start 仍按 task.sessionId 保存到父会话。
    active.session_id = native_sid
    active.runtime_context = runtime_context(server, native_sid, mode,
                                             preset=task.get("preset", "standard"), plan=task.get("planActive", task["kind"] == "plan"),
                                             executor=active.executor, prompts=task.get("manualApproval", False),
                                             branch=params["requestId"] if replaces_turn else None)
    if (queue_config or {}).get('cwd'):
        active.runtime_context.update(ownerWorkspace=server.workspace.root,workspace=queue_config['cwd'])
    active.replaces_turn=replaces_turn
    active.plan_revision=task.get("planRevision")
    active.mode_revision=task.get("modeRevision")
    from executors import capabilities
    active.runtime_context["teamEnabled"]=task.get("teamEnabled",False)
    if native_sid!=task.get("sessionId"):
        active.runtime_context["parentWorkflowSession"]=task.get("sessionId")
    from knowledge.tools import prepare as prepare_knowledge
    try:
        prepare_knowledge(active,routing_messages[0]["content"] if routing_messages else "",
                          disabled=bool(kernel_control or intent.get("backgroundDispatch")))
    except (OSError,ValueError,sqlite3.Error) as error:
        scoped.finish(params['requestId'],active)
        raise ModelError(503,"knowledge_unavailable","无法打开本机知识库，请检查目录权限和磁盘空间") from error
    if not capabilities(active.executor).get("parallelTools"):
        preferences = {**preferences, "maxParallelToolCalls": 1}
    if mode in TOOL_MODES:
        stream = agent_stream(server, params["requestId"], active, payload, mode,
                              {**preferences, "sessionPreset": task.get("preset", "standard"), "planMode": task.get("planActive", task["kind"] == "plan")},
                              team_enabled=task["teamEnabled"],
                              team_guard=lambda: server.modes.team_enabled(task["sessionId"]))
    else:
        stream = dispatch(server.omlx, params["requestId"], active, payload)
    actual_mode = turn_mode(active)
    if server.history is not None:
        owner = _runs_of(server)
        try:
            owner.start(params['requestId'], task.get('sessionId') or active.runtime_context['sessionId'],
                        active, payload, stream, route.get('provider') or 'oMLX', task['kind'], client_turn)
        except Exception:
            active.cancel(); stream.close(); server.omlx.finish(params['requestId'], active)
            raise
        return {"owned": True, "requestId": params["requestId"], "executor": active.executor, "task": task["kind"], "mode": actual_mode}
    return {"owned": False, "stream": stream, "active": active, "executor": active.executor, "task": task["kind"]}


def validate_origin(origin: str) -> str:
    try:
        parts = urlsplit(origin)
        port = parts.port
    except ValueError as exc:
        raise ValueError("Invalid trusted origin") from exc
    if (parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "localhost")
            or port is None or port < 1 or port > 65535 or parts.username is not None
            or parts.password is not None or parts.path or parts.query or parts.fragment
            or origin != f"http://{parts.hostname}:{port}"):
        raise ValueError("Trusted origin must be an explicit http://127.0.0.1:PORT or http://localhost:PORT origin")
    return origin


def is_binary(data: bytes) -> bool:
    if not data:
        return False
    if 0 in data:
        return True
    suspicious = sum(1 for byte in data if 1 <= byte <= 8 or 14 <= byte <= 31 or byte == 127)
    return suspicious / len(data) > 0.3


class Workspace:
    """All lookups walk from the retained root descriptor; symlinks are never followed."""
    def __init__(self, root: str):
        if not all(hasattr(fs, name) for name in ("O_NOFOLLOW", "O_DIRECTORY")):
            raise RuntimeError("This platform lacks required secure directory-open flags")
        self.root = str(Path(root).resolve(strict=True))
        self.fd = fs.open(self.root, os.O_RDONLY | fs.O_DIRECTORY | fs.O_NOFOLLOW | fs.O_CLOEXEC)

    def close(self) -> None:
        fs.close(self.fd)

    def _components(self, path: object) -> list[str]:
        if fs.WINDOWS and isinstance(path, str):
            path = path.replace("\\", "/")
            if path.startswith("/") or (os.path.splitdrive(path)[0] and not os.path.isabs(path)):
                raise RequestError(403, "outside_workspace", "Drive-relative and device paths are not allowed")
        if not isinstance(path, str) or not path or "\x00" in path or "\\" in path:
            raise RequestError(400, "invalid_path", "A valid workspace path is required")
        raw = path.split("/")
        if ".." in raw:
            raise RequestError(403, "outside_workspace", "Path traversal is not permitted")
        if os.path.isabs(path):
            try:
                if os.path.normcase(os.path.commonpath((self.root, path))) != os.path.normcase(self.root):
                    raise RequestError(403, "outside_workspace", "Path is outside the authorized workspace")
            except ValueError as exc:
                raise RequestError(403, "outside_workspace", "Path is outside the authorized workspace") from exc
            path = os.path.relpath(path, self.root)
        parts = [part for part in path.replace(os.sep, "/").split("/") if part not in ("", ".")]
        if fs.WINDOWS and any(not fs.valid_component(part) for part in parts):
            raise RequestError(400, "invalid_path", "Invalid Windows file name")
        return parts

    def _open(self, parts: list[str], directory: bool) -> int:
        fd = fs.dup(self.fd)
        try:
            for index, part in enumerate(parts):
                is_dir = index < len(parts) - 1 or directory
                flags = os.O_RDONLY | fs.O_NOFOLLOW | fs.O_CLOEXEC | fs.O_NONBLOCK
                if is_dir:
                    flags |= fs.O_DIRECTORY
                next_fd = fs.open(part, flags, dir_fd=fd)
                fs.close(fd)
                fd = next_fd
            if not directory and not stat.S_ISREG(fs.fstat(fd).st_mode):
                raise RequestError(400, "not_file", "Path is not a regular file")
            return fd
        except BaseException:
            fs.close(fd)
            raise

    def readdir(self, params: dict) -> list[dict]:
        if set(params) - {"path", "includeHidden"} or not isinstance(params.get("includeHidden", False), bool):
            raise RequestError(400, "invalid_request", "Invalid readdir parameters")
        parts = self._components(params.get("path"))
        fd = self._open(parts, True)
        try:
            result = []
            with fs.scandir(fd) as entries:
                for entry in entries:
                    if not params.get("includeHidden", False) and entry.name.startswith("."):
                        continue
                    # Refuse links and special files entirely: neither their targets nor a made-up type is exposed.
                    if fs.is_link(entry):
                        continue
                    if entry.is_dir(follow_symlinks=False):
                        kind = "directory"
                    elif entry.is_file(follow_symlinks=False):
                        kind = "file"
                    else:
                        continue
                    result.append({"name": entry.name, "path": os.path.join(self.root, *parts, entry.name),
                                   "type": kind, "isSymbolicLink": False})
                    if len(result) > MAX_ENTRIES:
                        raise RequestError(413, "too_many_entries", "Directory exceeds the listing limit")
            return sorted(result, key=lambda item: (item["type"] != "directory", item["name"].casefold(), item["name"]))
        finally:
            fs.close(fd)

    def read_text(self, params: dict) -> dict:
        if set(params) - {"path", "offset", "length"}:
            raise RequestError(400, "invalid_request", "Invalid read parameters")
        parts = self._components(params.get("path"))
        offset = params.get("offset", 0)
        length = params.get("length", DEFAULT_READ)
        if (not isinstance(offset, int) or isinstance(offset, bool) or offset < 0 or offset > 2**53 - 1
                or not isinstance(length, int) or isinstance(length, bool) or length < 1):
            raise RequestError(400, "invalid_request", "offset and length must be non-negative and positive integers")
        length = min(length, MAX_READ)
        fd = self._open(parts, False)
        try:
            total = fs.fstat(fd).st_size
            data = fs.pread(fd, min(length, max(total - offset, 0)), offset) if offset < total else b""
            binary = is_binary(data)
            return {"path": params["path"], "content": "" if binary else data.decode("utf-8", errors="replace"),
                    "offset": offset, "bytesRead": len(data), "totalBytes": total,
                    "truncated": offset + len(data) < total, "isBinary": binary}
        finally:
            fs.close(fd)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    # Default accept queue is 5; bursty renderer/host polling overflows it and
    # the kernel RSTs new connections ("Failed to fetch" toasts / ECONNRESET).
    request_queue_size = 128
    # Restart after a completed HTTP connection leaves the old socket in TIME_WAIT.
    # SO_REUSEADDR does not permit a second live listener on the same address.
    allow_reuse_address = True

    def __init__(self, port: int, workspace: Workspace, origin: str, frontend: Workspace | None = None, omlx: OmlxBridge | None = None, deeksuck: DeekSuckBridge | None = None, *, title_provider=None):
        self.terminals = Terminals(workspace.root) if frontend and AVAILABLE else None
        self.approvals = Approvals()
        self.questions = Questions()
        self.mcp = None
        self.workflow = None
        self.workflow_lock = threading.Lock()
        self.history = None
        self.titles = None
        self.title_provider = title_provider
        self.runs = None
        self.runs_lock = threading.Lock()
        self.remote = None
        self.remote_lock = threading.Lock()
        self.native_actors = None
        self.native_services = None
        self.native_services_lock = threading.Lock()
        self.internal_capability = secrets.token_urlsafe(32)
        self.local_features = None
        self.local_features_lock = threading.Lock()
        self.data_root = None
        self.knowledge = None
        self.workspace_contexts = None
        self.workspace_contexts_lock = threading.Lock()
        self.preferences = Preferences()
        self.modes = Modes(lambda: self.history, lambda: self.preferences)
        self.workspace = workspace
        self.frontend = frontend
        self.omlx = omlx
        if omlx is not None and hasattr(omlx, 'for_account'):
            omlx.owner = self
        self.deeksuck = deeksuck
        self.account_token = None
        self.origin = validate_origin(origin)
        super().__init__(("127.0.0.1", port), Handler)
        self.expected_host = f"127.0.0.1:{self.server_address[1]}"
        if frontend is not None and self.origin != f"http://{self.expected_host}":
            self.server_close()
            raise ValueError("Embedded frontend requires --origin to match the exact service address")

    def server_close(self):
        super().server_close()
        if self.workspace_contexts is not None:self.workspace_contexts.close()
        if self.native_services is not None:self.native_services.close()
        if self.titles is not None:self.titles.close()
        if self.native_actors is not None:self.native_actors.close()
        if self.runs is not None:self.runs.finish_shutdown()
        if self.mcp is not None:self.mcp.close()
        # The host owns worktree leases. It must outlive the consumers that
        # release those leases after the final kernel event is journaled.
        if self.local_features is not None:self.local_features.close()
        if self.knowledge is not None:self.knowledge.close()

    def feature_account(self):
        row=self.deeksuck._get(self.account_token) if self.deeksuck else None
        return {'cookie':LOCAL_COOKIE+'='+self.account_token,'userId':row['user']['id'],'origin':row['origin']} if row else None


def computer_permission_status():
    # 只读取 macOS 当前授权，不弹窗、不采集屏幕。内置工具每次操作使用独立系统进程。
    import ctypes
    if sys.platform=='win32':
        try:
            ctypes.WinDLL('UIAutomationCore.dll')
            ctypes.WinDLL('user32.dll')
        except OSError:
            return {'available':False,'reason':'无法加载 Windows UI 自动化组件'}
        return {'available':True,'platform':'win32','grantOwner':'Natsum','grantOwnerDisplayName':'Natsum'}
    if sys.platform!='darwin':
        return {'available':False,'reason':'此系统暂不支持电脑控制'}
    def check(framework,function):
        try:
            library=ctypes.CDLL('/System/Library/Frameworks/'+framework+'.framework/'+framework)
            query=getattr(library,function)
            query.restype=ctypes.c_bool
            query.argtypes=[]
            return 'granted' if query() else 'denied'
        except (AttributeError,OSError):
            return 'unknown'
    return {'available':True,'platform':'darwin','grantOwner':'Natsum','grantOwnerDisplayName':'Natsum',
            'accessibility':check('ApplicationServices','AXIsProcessTrusted'),
            'screenRecording':check('CoreGraphics','CGPreflightScreenCaptureAccess')}


class Handler(BaseHTTPRequestHandler):
    server: Server
    server_version = "NatsumLocal/0.1"

    def _native_services(self):
        return _native_services_of(self.server)

    def _feature_call(self, params, bridge=None, *, trusted_account=_REQUEST_ACCOUNT):
        if params.get('service') == 'providerRuntime':
            raise RequestError(403, 'internal_service', '该执行服务不向前端公开')
        token = self._account_token()
        row = self.server.deeksuck._get(token) if self.server.deeksuck else None
        account = ({'cookie': LOCAL_COOKIE + '=' + token, 'userId': row['user']['id'],
                    'origin': row['origin']} if row else None)
        if trusted_account is not _REQUEST_ACCOUNT:
            account = trusted_account
        mode = ('web-remote-replayable' if self.headers.get_all('X-Natsum-Remote-Auth', [])
                or self._header('X-Natsum-Client-Mode') == 'web-remote-replayable'
                else 'desktop-continuous')
        service = params.get('service')
        if service == 'providerSettings' and mode != 'desktop-continuous':
            if params.get('method') == 'getView':
                # Personal overlays contain secrets. Pocket uses the public model
                # directory, never the desktop's editable provider definitions.
                return {'revision': 0, 'providerTemplates': [], 'providerOrder': [], 'providers': []}
            raise RequestError(403, 'desktop_only', '请在本机管理供应商')
        # The original Electron MessagePort uses the private, capability-verified
        # sourceService route. A plain local Web request can also omit client mode.
        if (service in ('skillSync', 'mcpSync', 'pluginSync', 'userConfigSync', 'settingsSync')
                and params.get('method') in ('importSyncItems', 'exportSyncItems', 'importMarketplaceSourceArchive',
                                             'exportMarketplaceSourceArchive', 'importSelected', 'copyClaudeAgentsFileToGloomAgentsFile')
                and (mode != 'desktop-continuous' or self.api_path != '/v1/natsum/sourceService')):
            raise RequestError(403, 'desktop_only', '请在桌面端确认设备同步')
        if service=='offPeakTask':
            return self._runs().idle_tasks().call(params.get('method'),params.get('args',[]),token,
                params.get('executor'),mode!='desktop-continuous')
        if service=='cuaPermission':
            if mode!='desktop-continuous':
                raise RequestError(403,'desktop_only','请在本机管理电脑控制权限')
            args=params.get('args') or []
            method=params.get('method')
            if method=='getStatus':return computer_permission_status()
            if method in ('getControl','setControl'):
                from desktop_control import consent
                root=getattr(self.server,'owner',self.server).data_root
                status=computer_permission_status()
                if method=='setControl' and (len(args)!=1 or type(args[0]) is not bool):
                    raise RequestError(400,'invalid_consent','开关无效')
                if method=='setControl' and args[0] and not status.get('available'):
                    raise RequestError(409,'unsupported_control',status['reason'])
                return dict(status,enabled=consent(root,args[0] if method=='setControl' else None))
            if method=='restartHelper':
                status=computer_permission_status()
                if not status.get('available'):return {'ok':False,'reason':status['reason']}
                # 本机无常驻权限 Helper，下一次点击或截图直接由全新系统进程完成。
                return {'ok':True,'status':status}
            if method=='cancelOnboarding':return None
            if method=='openOnboarding' and sys.platform=='darwin':
                import subprocess
                options=args[0] if args and isinstance(args[0],dict) else {}
                status=computer_permission_status()
                required=options.get('requiredPermissions') or []
                if not isinstance(required,list):raise RequestError(400,'invalid_permissions','权限类型无效')
                permission=options.get('initialPermission') or next(iter(required),None) or ('accessibility' if status.get('accessibility')!='granted' else 'screen_recording')
                pane={'accessibility':'Privacy_Accessibility','screen_recording':'Privacy_ScreenCapture'}.get(str(permission))
                if not pane:raise RequestError(400,'invalid_permissions','权限类型无效')
                result=subprocess.run(['/usr/bin/open','x-apple.systempreferences:com.apple.preference.security?'+pane],timeout=10,check=False)
                return {'success':result.returncode==0,'returnedFromSettings':False,'shouldRestartHelper':False}
            raise RequestError(400,'unsupported_permission_method','当前平台没有此权限操作')
        if service == 'terminal' and params.get('method') == 'create':
            args = params.get('args')
            if isinstance(args, list) and args and isinstance(args[0], dict) and 'cwd' not in args[0]:
                target = self.server
                encoded = self._header('X-Natsum-Workspace')
                if encoded:
                    from workspace_context import WorkspaceContexts
                    with target.workspace_contexts_lock:
                        if target.workspace_contexts is None:
                            target.workspace_contexts = WorkspaceContexts(target)
                    target = target.workspace_contexts.select(encoded)
                params = {**params, 'args': [{**args[0], 'cwd': target.workspace.root}, *args[1:]]}
        if service=='hooks' and params.get('method')=='grantWorkspaceHookTrust':
            from workspace_hooks import enabled
            if mode!='desktop-continuous' or not enabled(self.server):
                return {'accepted':False,'reasonCode':'workspace_hooks_blocked_by_policy'}
            target=(params.get('args') or [{}])[0]
            if (not isinstance(target,dict) or target.get('workspacePath')!=self.server.workspace.root or
                    target.get('workspaceIdentity') not in (None,self.server.workspace.root)):
                return {'accepted':False,'reasonCode':'workspace_hooks_snapshot_mismatch'}
            # Desktop sends workspaceIdentity for a local binding, too. Forward
            # only the verified local path, never a user-chosen remote identity.
            params={**params,'args':[{k:v for k,v in target.items() if k!='workspaceIdentity'}]}
            return self._native_services().call({**params,'service':'agent','trustedClientMode':mode},bridge=bridge,account=account)
        if service=='agent' and params.get('method')=='sendConversationCommandV4':
            from raw_mode_commands import typed_envelope
            params=typed_envelope(self.server,params)
        if service in ('agent','tasks') and params.get('method')=='sendPrompt':
            from raw_mode_commands import native_prompt
            receipt=native_prompt(self,params,bridge,account,mode=='web-remote-replayable')
            if receipt is not None:return receipt
        if service in ('agent', 'nativeRemote'):
            return self._native_services().call({**params,'trustedClientMode':mode}, bridge=bridge,account=account)
        if service == 'tasks' and params.get('method') in self._native_services().describe(params.get('executor','auto'))['tasks']:
            try:
                return self._native_services().call({**params,'trustedClientMode':mode}, bridge=bridge,account=account)
            except ModelError as error:
                # The native adapter advertises conversation organization but cannot
                # always serve it (no ready kernel, no original facade). The local
                # task index owns the same wire contract, so answer from it instead
                # of failing the caller: restoreList() reads any error here as
                # "this workspace has no saved conversations".
                if error.code != 'native_adapter_missing' or params.get('method') not in LOCAL_CONVERSATION_METHODS:
                    raise
        # Not advertised by the native adapter: fall through to the local worker,
        # which serves these conversation-organization methods from its own index.
        if service == 'events':
            args = params.get('args')
            target = args[0] if isinstance(args, list) and args and isinstance(args[0], dict) else {}
            native = self._native_services()
            if (target.get('service') in ('session', 'agent', 'nativeRemote')
                    or target.get('service')=='tasks' and target.get('event') in native.describe(params.get('executor','auto'))['tasks']
                    or native.owns_subscription(target.get('id'))):
                return native.events_call(params.get('method'),args or [],account=account,executor=params.get('executor','auto'),
                                          client_mode=mode,attachment_id=params.get('attachmentId'))
        result = _local_features_of(self.server).call({key:value for key,value in params.items() if key!='attachmentId'},
                                                account=account, client_mode=mode)
        if service=='hooks' and params.get('method')=='loadHooks' and params.get('args'):
            target=params['args'][0]
            if isinstance(target,dict) and target.get('sessionId'):
                from workspace_hooks import attach
                return attach(self._native_services(),target,result,account,mode)
        if service == 'runtime' and params.get('method') == 'describe':
            if mode=='desktop-continuous' and sys.platform=='darwin':
                result['cuaPermission']=['getStatus','getControl','setControl','restartHelper','openOnboarding','cancelOnboarding']
            from idle_tasks import METHODS as idle_methods
            result['offPeakTask']=list(idle_methods)
            result['hooks']=list(dict.fromkeys([*result.get('hooks',[]),'grantWorkspaceHookTrust']))
            for name, members in self._native_services().describe(params.get('executor', 'auto')).items():
                result[name] = list(dict.fromkeys([*result.get(name, []), *members]))
        return result

    def _event_batch(self, params, bridge):
        # 只合并同一连接的事件传输。先检查整批结构，再沿原始单项入口逐条鉴权和确认。
        method = {"pollBatch": "poll", "subscribeBatch": "subscribe",
                  "unsubscribeBatch": "unsubscribe"}[params["method"]]
        items = params.get("args")
        def valid(item):
            if (not isinstance(item,dict) or not isinstance(item.get("service"),str)
                    or not isinstance(item.get("id"),str) or not 1 <= len(item["id"]) <= 128):
                return False
            if method=="poll":
                return (set(item)=={"id","service","after","limit"}
                        and type(item["after"]) is int and item["after"]>=0
                        and type(item["limit"]) is int and 1<=item["limit"]<=1000)
            if method=="subscribe":
                return set(item)<={"id","service","event","arg"} and isinstance(item.get("event"),str)
            return set(item)=={"id","service"}
        if not isinstance(items,list) or not 1<=len(items)<=32 or not all(map(valid,items)):
            raise RequestError(400,"invalid_event","事件批次参数无效")
        if method!="poll" and (not isinstance(params.get("attachmentId"),str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}",params["attachmentId"])):
            raise RequestError(400,"invalid_attachment","服务连接标识无效")
        replies=[]
        for item in items:
            try:
                value=self._feature_call({**params,"method":method,"args":[item]},bridge=bridge)
                replies.append({"value":value})
            except (ModelError,RequestError,AuthError) as error:
                replies.append({"status":error.status,"error":{"code":error.code,"message":error.message}})
        return replies

    def _runs(self):
        return _runs_of(self.server)

    def _remote(self):
        with self.server.remote_lock:
            if self.server.remote is None:
                from remote import RemoteBinding
                self.server.remote=RemoteBinding(self.server)
        return self.server.remote

    def _account_token(self):
        remote_auth=self.headers.get_all('X-Natsum-Remote-Auth',[])
        if remote_auth:
            return self.server.remote.authorize(remote_auth[0]) if len(remote_auth)==1 and self.server.remote is not None else None
        return get_cookie(self._header('Cookie'),LOCAL_COOKIE)

    def _mode_headers(self, facts):
        if not facts:
            return
        self.send_header('X-Natsum-Permission',facts['permission'])
        self.send_header('X-Natsum-Plan-Active','true' if facts['planActive'] else 'false')
        if 'modeRevision' in facts:
            self.send_header('X-Natsum-Mode-Revision',str(facts['modeRevision']))
        if facts.get('nativeMode'):
            self.send_header('X-Natsum-Native-Mode',quote(facts['nativeMode'],safe=''))

    def _run_events(self,events,executor=None,task=None,mode=None,*,owned=True):
        self.send_response(200)
        self.send_header('Content-Type','application/x-ndjson; charset=utf-8')
        if owned:self.send_header('X-Natsum-Run-Owner','server')
        if executor:self.send_header('X-Natsum-Executor',executor)
        if task:self.send_header('X-Natsum-Task',task)
        self._mode_headers(mode)
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Access-Control-Allow-Origin',self.server.origin)
        self.send_header('Vary','Origin')
        self.end_headers()
        try:
            for frame in events:
                self.wfile.write((json.dumps(frame,ensure_ascii=True,separators=(',',':'))+'\n').encode('utf-8'))
                self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError):
            # 网页/手机只是订阅者；断线不能取消服务端拥有的原生长任务。
            pass
        finally:events.close()

    def log_message(self, *_args: object) -> None:
        pass  # Do not log user paths or file contents.

    def _header(self, name: str) -> str | None:
        values = self.headers.get_all(name, [])
        return values[0] if len(values) == 1 else None

    def _authorize(self) -> None:
        if self.headers.get_all('X-Natsum-Remote-Auth',[]) and not self._account_token():
            raise RequestError(403,'remote_owner_mismatch','远控实例授权已失效')
        if self._header("Host") != self.server.expected_host or self._header("Origin") != self.server.origin:
            raise RequestError(403, "forbidden", "Untrusted request origin or host")
        self.api_path = self.path.removeprefix("/natsum-files") if self.path.startswith("/natsum-files/") else self.path
        if self.api_path not in ENDPOINTS:
            raise RequestError(404, "not_found", "Unknown endpoint")

    def do_GET(self) -> None:
        frontend = self.server.frontend
        if frontend is None or self._header("Host") != self.server.expected_host:
            self._response(403, {"error": {"code": "forbidden", "message": "Static frontend unavailable or untrusted host"}})
            return
        if self.path=='/healthz':
            self._response(200,{'ok':True})
            return
        if urlsplit(self.path).path.startswith('/natsum-files/v1/natsum/content/'):
            try:
                # Only an active original random lease can resolve. Its files
                # are validated public publications; opaque sandbox resource
                # requests intentionally carry no account Cookie.
                from content_resource import serve
                serve(self)
            except ModelError as error:self._response(error.status,{'error':{'code':error.code,'message':error.message}})
            return
        if urlsplit(self.path).path.startswith('/natsum-files/v1/natsum/feedbackDownload/'):
            try:
                from site_download import feedback_attachment
                feedback_attachment(self)
            except AuthError as error:self._response(error.status,{'error':{'code':error.code,'message':error.message}})
            return
        if urlsplit(self.path).path.startswith('/natsum-files/v1/natsum/media/'):
            try:
                from media_resource import serve
                serve(self)
            except ModelError as error:self._response(error.status,{'error':{'code':error.code,'message':error.message}})
            return
        if urlsplit(self.path).path.startswith('/natsum-files/v1/natsum/shareDownload/'):
            try:
                from share_resources import download
                download(self)
            except AuthError as error:self._response(error.status,{'error':{'code':error.code,'message':error.message}})
            return
        if urlsplit(self.path).path=="/natsum-files/v1/natsum/site-resource":
            try:
                if self._header("Sec-Fetch-Site") not in (None,"same-origin"):
                    raise AuthError(403,"forbidden","资源来源验证失败")
                path=parse_qs(urlsplit(self.path).query).get("path",[""])[0]
                value,content_type=self.server.deeksuck.resource(self._account_token(),path)
                self.send_response(200);self.send_header("Content-Type",content_type)
                self.send_header("Content-Length",str(len(value)));self.send_header("Cache-Control","no-store")
                self.end_headers();self.wfile.write(value)
            except AuthError as error:self._response(error.status,{"error":{"code":error.code,"message":error.message}})
            except OSError:self._response(503,{"error":{"code":"resource_unavailable","message":"本机账号图片暂不可用"}})
            return
        try:
            path = unquote(urlsplit(self.path).path)
            if path == "/":
                path = "/natsum.html"
            if path not in ("/natsum.html", "/favicon.ico") and not any(path.startswith(prefix) for prefix in ("/assets/", "/material-icons/", "/pdfjs/")):
                raise RequestError(404, "not_found", "Asset not found")
            parts = frontend._components(path.lstrip("/"))
            fd = frontend._open(parts, False)
            try:
                size = fs.fstat(fd).st_size
                content_type = mimetypes.guess_type(path)[0] or "application/octet-stream"
                # The gateway explicitly negotiates gzip for immutable assets.
                # Compress before the public device tunnel, never user data or
                # negotiated range responses. Keep per-request memory bounded.
                compressed = None
                if (16*1024 <= size <= 16*1024*1024 and path.startswith("/assets/")
                        and path.endswith((".js",".mjs",".css",".wasm"))
                        and self._header("X-Natsum-Client-Mode") == "web-remote-replayable"
                        and self._header("Accept-Encoding") == "gzip" and not self.headers.get_all("Range")):
                    with os.fdopen(fd,"rb",closefd=False) as source:
                        compressed = gzip.compress(source.read(size),compresslevel=4,mtime=0)
                self.send_response(200)
                self.send_header("Content-Type", content_type)
                if compressed is not None:
                    self.send_header("Content-Encoding","gzip")
                    self.send_header("Vary","Accept-Encoding")
                self.send_header("Content-Length", str(size if compressed is None else len(compressed)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                # Creator's original evaluator executes accepted client halves
                # with Function(); disabling it removes the upstream feature.
                if path.startswith("/assets/dumps/"):
                    self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'none'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-eval' 'wasm-unsafe-eval'; worker-src 'self' blob:; font-src 'self' data:; frame-src 'none'; frame-ancestors 'self'; object-src 'none'; base-uri 'self'; form-action 'none'")
                else:
                    self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline' 'unsafe-eval' 'wasm-unsafe-eval'; worker-src 'self' blob:; font-src 'self' data:; object-src 'none'; base-uri 'self'; form-action 'none'")
                self.end_headers()
                if compressed is not None:
                    self.wfile.write(compressed)
                else:
                    with os.fdopen(fd, "rb", closefd=False) as source:
                        shutil.copyfileobj(source, self.wfile)
            finally:
                fs.close(fd)
        except RequestError as error:
            self._response(error.status, {"error": {"code": error.code, "message": error.message}})
        except OSError:
            self._response(404, {"error": {"code": "not_found", "message": "Asset not found"}})

    def _response(self, status: int, payload: object, cors: bool = False, cookie: str | None = None) -> None:
        data = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        if cors:
            self.send_header("Access-Control-Allow-Origin", self.server.origin)
            self.send_header("Vary", "Origin")
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            # 页面切换会主动取消未完成的轮询，响应已经失去接收方。
            self.close_connection = True

    def do_OPTIONS(self) -> None:
        try:
            self._authorize()
            if self._header("Access-Control-Request-Method") != "POST":
                raise RequestError(403, "forbidden", "Unsupported preflight method")
            headers = self._header("Access-Control-Request-Headers") or ""
            allowed_headers = {"content-type", "x-natsum-intent"} if self.api_path.startswith("/v1/natsum/auth/") else {"content-type"}
            if any(value.strip().lower() not in allowed_headers for value in headers.split(",") if value.strip()):
                raise RequestError(403, "forbidden", "Unsupported preflight headers")
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", self.server.origin)
            self.send_header("Access-Control-Allow-Methods", "POST")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-Natsum-Intent, X-Natsum-Workspace")
            self.send_header("Vary", "Origin")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
        except RequestError as error:
            self._response(error.status, {"error": {"code": error.code, "message": error.message}})

    def do_POST(self) -> None:
        authorized = False
        admission = None
        try:
            self.server = getattr(self.server, 'owner', self.server)
            self._authorize()
            authorized = True
            if self.api_path=='/v1/natsum/feedbackUpload':
                from site_upload import feedback_part
                feedback_part(self)
                return
            if self.api_path=='/v1/natsum/shareUpload':
                from share_resources import upload
                upload(self)
                return
            if self.api_path == '/v1/natsum/nativeFetch':
                encoded = self._header('X-Natsum-Workspace')
                if encoded:
                    from workspace_context import WorkspaceContexts
                    owner = self.server
                    with owner.workspace_contexts_lock:
                        if owner.workspace_contexts is None:
                            owner.workspace_contexts = WorkspaceContexts(owner)
                    self.server = owner.workspace_contexts.select(encoded)
                scoped = self.server.omlx
                if scoped is not None and hasattr(scoped,'for_account'):
                    scoped = scoped.for_account(self.server.deeksuck,self._account_token())
                from native_fetch import relay
                relay(self,scoped)
                return
            if self.headers.get_all("Transfer-Encoding") or self._header("Content-Type") != "application/json":
                raise RequestError(400, "invalid_request", "Expected application/json with a fixed content length")
            content_length = self._header("Content-Length")
            if content_length is None or not content_length.isascii() or not content_length.isdigit():
                raise RequestError(400, "invalid_request", "Content-Length is required")
            if self.api_path in PRIVATE_ENDPOINTS:
                supplied = self._header('X-Natsum-Local-Capability') or ''
                if not hmac.compare_digest(supplied.encode(), self.server.internal_capability.encode()):
                    raise RequestError(403, 'internal_capability_required', '此操作仅由本机存储和工作区管理器调用')
            if len(content_length) > 12 or int(content_length) > BODY_LIMITS.get(self.api_path, MAX_BODY):
                raise RequestError(413, "too_large", "Request body is too large")
            try:
                params = json.loads(self.rfile.read(int(content_length)))
            except (ValueError, UnicodeDecodeError) as exc:
                raise RequestError(400, "invalid_request", "Invalid JSON body") from exc
            if not isinstance(params, dict):
                raise RequestError(400, "invalid_request", "Expected a JSON object")
            if self.api_path == '/v1/natsum/chat' and 'scheduledTask' in params:
                supplied = self._header('X-Natsum-Local-Capability') or ''
                if not supplied or not hmac.compare_digest(supplied.encode(), self.server.internal_capability.encode()):
                    raise RequestError(403, 'internal_capability_required', '仅允许本机调度器提交定时任务')
            from workspace_context import WorkspaceContexts, is_workspace_request
            workspace_headers = self.headers.get_all('X-Natsum-Workspace', [])
            if len(workspace_headers) > 1:
                raise RequestError(400, 'invalid_workspace', '项目目录请求重复')
            if workspace_headers and is_workspace_request(self.api_path, params):
                owner = self.server
                with owner.workspace_contexts_lock:
                    if owner.workspace_contexts is None:
                        owner.workspace_contexts = WorkspaceContexts(owner)
                self.server = owner.workspace_contexts.select(workspace_headers[0])
            scoped = self.server.omlx
            if scoped is not None and hasattr(scoped, "for_account"):
                scoped = scoped.for_account(self.server.deeksuck, self._account_token())
                if (hasattr(scoped, 'for_pocket') and (self.headers.get_all('X-Natsum-Remote-Auth', []) or
                        self._header('X-Natsum-Client-Mode') == 'web-remote-replayable')):
                    scoped = scoped.for_pocket()
            if self.api_path == '/v1/natsum/chat':
                from native_admission import begin
                admission = begin(self.server, params.get('sessionId'))
            if self.api_path.startswith("/v1/natsum/auth/"):
                if self.server.deeksuck is None:
                    raise RequestError(503, "account_unavailable", "本机账号服务尚未启用")
                if self._header("X-Natsum-Intent") != "1" or self._header("Sec-Fetch-Site") == "cross-site":
                    raise RequestError(403, "csrf_rejected", "账号请求来源验证失败")
                cookie_headers = self.headers.get_all("Cookie", [])
                if len(cookie_headers) > 1:
                    raise RequestError(400, "invalid_request", "账号会话格式无效")
                cookie_header = cookie_headers[0] if cookie_headers else None
                remote_window=(self._header('X-Natsum-Client-Mode')=='web-remote-replayable'
                               or bool(self.headers.get_all('X-Natsum-Remote-Auth',[])))
                if remote_window and not self.api_path.endswith('/session'):
                    raise RequestError(403,'desktop_only','请在网站管理 Pocket 账号')
                local_token = self._account_token()
                site_cookie = get_cookie(cookie_header, SITE_COOKIE)
                new_token = None
                clear = False
                if self.api_path == "/v1/natsum/auth/session":
                    if params:
                        raise RequestError(400, "invalid_request", "Session 不接受参数")
                    data, new_token = self.server.deeksuck.session(local_token, site_cookie)
                    clear = not data.get("authenticated") and local_token is not None
                elif self.api_path == "/v1/natsum/auth/setup":
                    if not self.server.deeksuck.managed_url or self.server.deeksuck.origin()!=self.server.deeksuck.managed_url:
                        raise RequestError(409,"account_not_managed","已有 Deeksuck 服务请使用原站点管理入口")
                    from embedded_deeksuck import setup
                    data=setup(params)
                elif self.api_path == "/v1/natsum/auth/login":
                    data, new_token = self.server.deeksuck.login(params, local_token)
                    if self.server.remote is not None:self.server.remote.logout(self.server.remote.token)
                elif self.api_path == "/v1/natsum/auth/register":
                    data = self.server.deeksuck.register(params)
                else:
                    if params:
                        raise RequestError(400, "invalid_request", "Logout 不接受参数")
                    if self.server.remote is not None:self.server.remote.logout(local_token)
                    data = self.server.deeksuck.logout(local_token)
                    clear = True
                # Pocket 验证自己的站点身份，不能覆盖桌面窗口的执行账号或发起第二次注册。
                if data.get('authenticated') and not remote_window:
                    if new_token and self.server.remote is not None and self.server.remote.token==local_token:
                        self.server.remote.logout(local_token)
                    self.server.account_token=new_token or local_token
                    # 普通设备等模型选择同步后才建立隧道。管理员使用网站本机挂载。
                elif clear and not remote_window and local_token==self.server.account_token:
                    if self.server.remote is not None:self.server.remote.logout(local_token)
                    self.server.account_token=None
                if not remote_window and self.server.local_features is not None:self.server.local_features.refresh_account()
                cookie = None
                if new_token:
                    cookie = f"{LOCAL_COOKIE}={new_token}; Path=/; HttpOnly; SameSite=Strict; Max-Age={TTL_SECONDS}"
                elif clear:
                    cookie = f"{LOCAL_COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"
                self._response(200, {"value": data}, cors=True, cookie=cookie)
                return
            if self.api_path in PRIVATE_ENDPOINTS:
                if self.api_path.endswith('/nativeClient'):
                    data=self._native_services().protocol_call({**params,'trustedClientMode':
                         'web-remote-replayable' if self.headers.get_all('X-Natsum-Remote-Auth',[])
                         or self._header('X-Natsum-Client-Mode')=='web-remote-replayable' else 'desktop-continuous'},bridge=scoped)
                elif self.api_path.endswith('/electronHost'):
                    from host_operations import ELECTRON_HOST_METHODS,ELECTRON_WORKER_METHODS
                    method=params.get('method');args=params.get('args',[])
                    if (set(params)-{'method','args','workspacePath'} or not isinstance(args,list)
                            or method not in ELECTRON_HOST_METHODS):
                        raise RequestError(400,'invalid_host_operation','桌面内部操作无效')
                    bridge=self.server.deeksuck
                    explicit_account=bool(self.headers.get_all('Cookie',[]))
                    host_token=self._account_token() if explicit_account else self.server.account_token
                    host_row=bridge._get(host_token) if bridge else None
                    host_account=({'cookie':LOCAL_COOKIE+'='+host_token,'userId':host_row['user']['id'],'origin':host_row['origin']}
                                  if host_row else None)
                    if method in ('browser.register','browser.poll','browser.respond','browser.unregister'):
                        data=self._native_services().host_browser_call(method,args,bridge=scoped)
                    elif method in ('appControl.command','sandbox.command'):
                        from native_app_input import dispatch
                        if not explicit_account and hasattr(self.server.omlx,'for_account'):
                            scoped=self.server.omlx.for_account(self.server.deeksuck,host_token)
                        data=dispatch(self.server,args,scoped,host_account,method=method)
                    elif method=='account.getIdentity':
                        if args:raise RequestError(400,'invalid_host_operation','账号身份读取不接受参数')
                        data=({'provider':'DeekSuck','origin':host_row['origin'],'userId':host_row['user']['id']}
                              if host_row else {'provider':None,'origin':bridge.origin() if bridge else None,'userId':None})
                    elif method in ELECTRON_WORKER_METHODS:
                        from provider_models import provider_worker
                        data=provider_worker(self.server).electron_host_call(method,args,account=host_account)
                    else:
                        if len(args)!=1 or not isinstance(args[0],dict) or set(args[0])!={'pluginId'}:
                            raise RequestError(400,'invalid_host_operation','插件内部查询无效')
                        target=params.get('workspacePath')
                        if target is not None and target!=self.server.workspace.root:
                            if not isinstance(target,str):raise RequestError(400,'invalid_workspace','项目目录格式无效')
                            from urllib.parse import quote
                            owner=self.server
                            with owner.workspace_contexts_lock:
                                if owner.workspace_contexts is None:owner.workspace_contexts=WorkspaceContexts(owner)
                            self.server=owner.workspace_contexts.select(quote(target,safe=''))
                        if not self.headers.get_all('Cookie',[]):
                            if self.server.omlx is not None and hasattr(self.server.omlx,'for_account'):
                                scoped=self.server.omlx.for_account(self.server.deeksuck,self.server.account_token)
                        data=self._native_services().host_plugin_query({'method':'plugins/readUserOptions','params':args[0]},bridge=scoped)
                elif self.api_path.endswith('/sourceApiControl'):
                    if params == {'method': 'releaseDesktop', 'params': {'ownerPid': os.getpid()}}:
                        # Windows SIGTERM is a hard termination. Close via the
                        # existing private owner capability so journals, Pocket
                        # device leases and native workers can be finalized.
                        from provider_models import provider_worker
                        from native_platform import NativePlatform
                        status = provider_worker(self.server).source_server_call('status', {})
                        activity = NativePlatform(self.server).call({'method': 'getDesktopSessionActivity'})
                        if (status.get('ownerPid') != os.getpid() or status.get('sourceApi')
                                or status.get('worktreeActivities') or activity['runningAgentSessionCount'] != 0):
                            raise RequestError(409, 'desktop_busy', '仍有任务在运行，请稍后重试')
                        self._response(200, {'value': {'closing': True}}, cors=True)
                        threading.Thread(target=self.server.shutdown, daemon=True).start()
                        return
                    if set(params)-{'method','params'} or params.get('method') not in ('serve','close','status') or not isinstance(params.get('params',{}),dict):
                        raise RequestError(400,'invalid_source_control','Source Server控制请求无效')
                    from provider_models import provider_worker
                    data=provider_worker(self.server).source_server_call(params['method'],params.get('params',{}))
                elif self.api_path.endswith('/nativeStorage'):
                    from native_storage import NativeStorage
                    operations = {'measureSessionData': 'measure_session_data',
                                  'purgeSessionData': 'purge_session_data',
                                  'releaseSessionsUnderDirectory': 'release_sessions_under_directory'}
                    name = operations.get(params.get('method'))
                    if name is None or set(params) != {'method', 'params'} or not isinstance(params.get('params'), dict):
                        raise RequestError(400, 'invalid_storage_operation', '本机存储操作无效')
                    data = getattr(NativeStorage(self.server), name)(params['params'])
                else:
                    source_request = None
                    if self.api_path.endswith('/sourceService'):
                        if set(params) != {'workspacePath', 'request'} or not isinstance(params.get('request'), dict):
                            raise RequestError(400, 'invalid_source_request', '来源服务请求无效')
                        source_request = params['request']
                    target = params.get('workspacePath')
                    if target is not None and target != self.server.workspace.root:
                        owner = self.server
                        with owner.workspace_contexts_lock:
                            if owner.workspace_contexts is None:
                                owner.workspace_contexts = WorkspaceContexts(owner)
                        from urllib.parse import quote
                        if not isinstance(target, str):
                            raise RequestError(400, 'invalid_workspace', '项目目录格式无效')
                        self.server = owner.workspace_contexts.select(quote(target, safe=''))
                    trusted_account = _REQUEST_ACCOUNT
                    if source_request is not None and not self.headers.get_all('Cookie',[]):
                        # Only the authenticated local Host seam follows its
                        # machine login after startup. Explicit caller cookies
                        # and every public API retain their own account scope.
                        trusted_account = self.server.feature_account()
                        if self.server.omlx is not None and hasattr(self.server.omlx,'for_account'):
                            scoped=self.server.omlx.for_account(self.server.deeksuck,self.server.account_token)
                    data = (self._feature_call(source_request, bridge=scoped,trusted_account=trusted_account) if source_request is not None
                            else self._native_services().worktree_command(params, bridge=scoped))
                self._response(200, {'value': data}, cors=True)
                return
            if self.api_path == '/v1/natsum/knowledge':
                if (self._header('X-Natsum-Intent')!='1' or self._header('Sec-Fetch-Site') not in ('same-origin',None)
                        or self.headers.get_all('X-Natsum-Remote-Auth',[])
                        or self._header('X-Natsum-Client-Mode')=='web-remote-replayable'):
                    raise RequestError(403,'local_library_required','知识库只在本机可用')
                from knowledge import handle as knowledge_call
                self._response(200, {'value': knowledge_call(self.server,params,bridge=scoped)}, cors=True)
                return
            if self.api_path in ("/v1/natsum/modelText","/v1/natsum/platform","/v1/natsum/gloom","/v1/natsum/services","/v1/natsum/site","/v1/natsum/mcp", "/v1/natsum/approval", "/v1/natsum/question", "/v1/natsum/kernels", "/v1/natsum/cc-switch",'/v1/natsum/clientContent','/v1/natsum/feedback','/v1/natsum/conversationShare'):
                if self._header("X-Natsum-Intent") != "1" or self._header("Sec-Fetch-Site") not in ("same-origin", None):
                    raise RequestError(403, "intent_required", "操作需要在工作台内确认")
                if self.api_path.endswith('/conversationShare'):
                    bridge=self.server.deeksuck or DeekSuckBridge(8800)
                    data=bridge.conversation_share(self._account_token(),params)
                elif self.api_path.endswith('/clientContent'):
                    bridge=self.server.deeksuck or DeekSuckBridge(8800)
                    data=bridge.client_content(self._account_token(),params)
                elif self.api_path.endswith('/feedback'):
                    bridge=self.server.deeksuck or DeekSuckBridge(8800)
                    data=bridge.feedback(self._account_token(),params)
                elif self.api_path.endswith("/gloom"):
                    if (params.get("service")=="events"
                            and params.get("method") in ("pollBatch","subscribeBatch","unsubscribeBatch")):
                        data=self._event_batch(params,scoped)
                    else:
                        data=self._feature_call(params, bridge=scoped)
                    if params.get("service")=="hooks" and params.get("method")=="loadHooks":
                        preferences=self.server.preferences.call({},self.server.history)["values"]
                        if preferences.get("gloom.hooksEnabled") is False:data["hooksEnabled"]=False
                elif self.api_path.endswith('/modelText'):
                    if scoped is None:
                        raise RequestError(503, 'backend_unavailable', '模型服务尚未启用')
                    from text_generation import generate_text
                    data = generate_text(self.server, scoped, params)
                elif self.api_path.endswith("/platform"):
                    from native_platform import NativePlatform
                    data = NativePlatform(self.server).call(params)
                elif self.api_path.endswith("/services"):
                    from local_services import manage
                    data = manage(params)
                elif self.api_path.endswith("/site"):
                    if self.server.deeksuck is None:
                        raise RequestError(503,"account_unavailable","请在模型设置中配置本机 Deeksuck 服务")
                    token=self._account_token()
                    if not self.server.deeksuck._get(token) and params.get("method","GET")=="GET" and urlsplit(params.get("path","")).path in ("/api/overview","/api/usage","/api/keys"):
                        from local_usage import site_usage
                        data=site_usage(self.server.history,params,self.server.origin)
                    else:
                        data = self.server.deeksuck.site(token,params)
                elif self.api_path.endswith("/kernels"):
                    if self.headers.get_all('X-Natsum-Remote-Auth',[]) or self._header('X-Natsum-Client-Mode')=='web-remote-replayable':
                        raise RequestError(403,'local_only','请直接在本机选择需要下载的内核')
                    if params != {"op":"prepare","id":"claude"}:
                        raise RequestError(400,"invalid_kernel","内核无效")
                    from kernel_install import prepare
                    prepare("claude")
                    data = {"executors":catalog()}
                elif self.api_path.endswith("/cc-switch"):
                    from cc_switch import list_state, switch_state, add_custom, remove_custom, relay_context
                    operation = params.get("op")
                    relay = relay_context(self.server.deeksuck, self.server.omlx)
                    relay_url = (relay or {}).get("baseUrl", "")
                    if operation == "list":
                        data = list_state(self.server.data_root, relay_base_url=relay_url)
                    elif operation == "switch":
                        data = switch_state(self.server.data_root, params.get("kernel"), params.get("provider"), relay=relay)
                        data["relayBaseUrl"] = relay_url
                    elif operation == "addCustom":
                        data = add_custom(self.server.data_root, params.get("kernel"), params.get("provider"))
                        data["relayBaseUrl"] = relay_url
                    elif operation == "removeCustom":
                        data = remove_custom(self.server.data_root, params.get("kernel"), params.get("provider"))
                        data["relayBaseUrl"] = relay_url
                    else:
                        raise RequestError(400, "invalid_operation", "未知的供应商切换操作")
                elif self.api_path.endswith("/approval"):
                    data = self.server.approvals.respond(params)
                elif self.api_path.endswith("/question"):
                    data = self.server.questions.respond(params)
                elif self.api_path.endswith('/mcp') and params=={'op':'openConfig'}:
                    if (not self.server.mcp or self.headers.get_all('X-Natsum-Remote-Auth',[])
                            or self._header('X-Natsum-Client-Mode')=='web-remote-replayable'):
                        raise RequestError(403,'desktop_only','请在本机编辑 MCP 配置')
                    data=self.server.mcp.open_config()
                elif self.api_path.endswith('/mcp') and params == {'op': 'status'}:
                    data = self.server.mcp.manage(params) if self.server.mcp else {'servers': []}
                    from native_web import status as native_web_status
                    data['nativeWeb'] = native_web_status(self.server, _local_features_of(self.server))
                elif self.server.mcp:
                    data = self.server.mcp.manage(params)
                else:
                    raise RequestError(503, "mcp_unavailable", "当前服务未启用 MCP")
            elif self.api_path == "/v1/natsum/question":
                data = self.server.questions.respond(params)
            elif self.api_path == "/v1/natsum/search-files":
                from dumps_files import search_files
                data = search_files(self.server.workspace, params)
            elif self.api_path == "/v1/natsum/forge":
                from forge import forge_request
                data = forge_request(self.server.workspace, params)
            elif self.api_path == "/v1/natsum/terminal":
                if (not self.server.terminals or self._header("X-Natsum-Intent") != "1" or
                        self._header("Sec-Fetch-Site") not in ("same-origin", None)):
                    raise RequestError(403, "terminal_disabled", "只读终端不可用")
                if params.get("op") == "start":
                    preferences = self.server.preferences.call({}, self.server.history)["values"]
                    if preferences.get("plugin.ui-sidebar-terminal") is False:
                        raise RequestError(403, "plugin_disabled", "只读终端插件已停用")
                data = self.server.terminals.call(params)
            elif self.api_path == "/v1/natsum/workflow":
                if not isinstance(params.get("id"), str) or params.get("op") not in ("inspect", "start", "poll", "cancel", "resolve", "reject","importSaved","inspectSaved","launchSaved"):
                    raise RequestError(400, "invalid_request", "无效的工作流操作")
                # The host, never imported workflow source, chooses workspace and access.
                params.pop("workspaceRoot", None)
                params.pop("permission", None)
                with self.server.workflow_lock:
                    if self.server.workflow is None or self.server.workflow.process.poll() is not None:
                        runner = Path(__file__).resolve().parents[1] / "natsum-workflow/runner.mjs"
                        self.server.workflow = LocalWorker("工作流", runner)
                saved_run=None
                op=params["op"]
                if op in ("importSaved","inspectSaved","launchSaved"):
                    from saved_workflows import SavedRun,install,exchange,require,launch_permission
                    name=params.get("name")
                    require(isinstance(name,str) and name and len(name)<=128,'工作流名称无效')
                    require(self._header("X-Natsum-Intent")=="1" and self._header("Sec-Fetch-Site") in ("same-origin",None),'请通过当前项目打开工作流')
                    if op=="importSaved":
                        data=install(self.server,name,params.get('definition'))
                    else:
                        scope=params.get("scope","project")
                        require(scope in ("global","project"),'工作流范围无效')
                        saved=self._feature_call(dict(service='agent',method='getSavedWorkflow',executor='zcode',
                            args=[dict(name=name,scope=scope,workspacePath=self.server.workspace.root)]),scoped)
                        require(saved.get('ok'),saved.get('detail') or '找不到此工作流')
                        checked=exchange(self.server,'inspect',saved=dict(meta=saved['meta'],script=saved['script']))
                        info=checked['inspection']
                        require(info.get('ok'),'\n'.join(d.get('message','') for d in info.get('diagnostics',[]))[:1000] or '工作流定义无效')
                        reads=any(k!='run' for k in info.get('operations',[])) or any(a.get('kind')=='file' for a in info.get('artifacts',[]))
                        commands=info.get('commands') or []
                        settings=self.server.preferences.call({}, self.server.history)['values']
                        ceiling=launch_permission(settings,params.get('permissionCeiling'))
                        data=dict(digest=info['digest'],reads=reads,commands=commands,
                                  requiresCommandConfirmation=bool(commands) and ceiling=='read-only')
                        if op=='launchSaved':
                            require(params.get('digest')==info['digest'],'工作流定义已变更，请重新确认')
                            require(not reads or params.get('allowWorkspace') is True,'需要确认读取权限')
                            auto=params.get('autoCommands') is True and ceiling!='read-only'
                            require(not commands or params.get('allowCommands') is True or auto,'请在当前权限下重新确认工作流命令')
                            from executors import capabilities
                            selected=params.get('selection')
                            kernel=params.get('executor')
                            from routing import KERNELS
                            require(kernel in ('auto','model') or (kernel in KERNELS and capabilities(kernel).get('workflow')),'当前内核不支持工作流')
                            from model_services import registered_model
                            remote=bool(self.headers.get_all('X-Natsum-Remote-Auth',[]) or self._header('X-Natsum-Client-Mode')=='web-remote-replayable')
                            require(isinstance(selected,dict) and registered_model(
                                scoped, selected.get('provider'), selected.get('id'), remote=remote),'请选择可用的模型')
                            require(isinstance(params.get('args',{}),dict),'工作流参数无效')
                            saved_run=SavedRun(self._runs(),self._account_token(),remote,params,info)
                            params=dict(op='start',id=params['id'],sessionId=saved_run.sid,runId=saved_run.key,
                                templateId='gloom-dwf-v1',definition=checked['definition'],digest=info['digest'],
                                arguments=params.get('args',{}),allowWorkspace=bool(reads or commands),allowCommands=bool(commands))
                if params["op"] == "start":
                    settings = self.server.preferences.call({}, self.server.history)["values"]
                    state = self.server.modes.change({"op": "get", "sessionId": params.get("sessionId")}, settings)
                    if params.get("allowCommands") is True:
                        if params.get("allowWorkspace") is not True or settings.get("plugin.ui-sidebar-terminal") is False:
                            raise RequestError(403, "command_denied", "工作流只读命令需要终端插件和本次工作区授权")
                    if params.get("allowWorkspace") is True:
                        if self._header("X-Natsum-Intent") != "1" or self._header("Sec-Fetch-Site") not in ("same-origin", None):
                            raise RequestError(403, "intent_required", "请在工作流启动面板确认读取工作区")
                        if settings.get("plugin.ui-sidebar-files") is False:
                            raise RequestError(403, "file_denied", "请先启用工作区文件插件")
                        params["workspaceRoot"] = str(self.server.workspace.root)
                    effective=state['permissions']['effectiveValue']
                    if saved_run:
                        # Recheck after inspection, including a stricter preference from a second window.
                        from modes import limit_permission
                        target=limit_permission(effective,ceiling)
                        if commands and auto and target=='read-only':
                            raise RequestError(409, 'stale_mode', '工作流权限已变更，请重新确认')
                        if target!=effective:
                            self.server.modes.change(dict(op='permission',sessionId=saved_run.sid,
                                value=target,expectedRevision=state['revision']),settings)
                        else:
                            # A model-free run never passes through chat admission. Pin the
                            # initial mode before its first history entry is committed.
                            self.server.modes.bind_permission(saved_run.sid,state['revision'])
                        effective=target
                    params["permission"]=effective
                if op not in ('inspectSaved','importSaved'):
                    packet = saved_run.launch_packet(params) if saved_run else self.server.workflow.exchange(params)
                    data = saved_run.start(packet) if saved_run else packet
            elif self.api_path == "/v1/natsum/settings":
                patch = params.get("patch")
                validated_gloom_fields = None
                if isinstance(patch, dict):
                    original_patch = {key[6:]: value for key, value in patch.items()
                                      if key.startswith('gloom.') and key != 'gloom.nativeModelSelection'}
                    if original_patch:
                        validated_gloom_fields = set(self._feature_call({'service':'settingsSchema','method':'validatePatch','args':[original_patch]}))
                clear_fields = params.get('clearFields')
                if clear_fields:
                    if (not isinstance(clear_fields, list) or len(clear_fields) > 64
                            or any(not isinstance(key, str) or not key.startswith('gloom.') for key in clear_fields)):
                        raise RequestError(400, 'invalid_settings', '设置重置字段无效')
                    validated_clear = self._feature_call({'service':'settingsSchema','method':'validateClearFields',
                        'args':[[key[6:] for key in clear_fields]]})
                    validated_gloom_fields = (validated_gloom_fields or set()) | set(validated_clear)
                if isinstance(patch, dict) and patch.get('gloom.nativeModelSelection') is not None:
                    selection = patch['gloom.nativeModelSelection']
                    if not isinstance(selection, dict):
                        raise RequestError(400, 'invalid_model', '模型选择格式无效')
                    model = next((item for item in models_for(scoped,selection.get('providerId'),selection.get('modelId'))
                                  if item['provider'] == selection.get('providerId')
                                  and item['id'] == selection.get('modelId')), None) if scoped else None
                    if model is None:
                        raise RequestError(400, 'invalid_model', '所选模型不在当前模型目录中')
                    options = selection.get('options', {})
                    if not isinstance(options, dict):
                        raise RequestError(400, 'invalid_model', '模型选项格式无效')
                    effort = options.get('reasoningLevel')
                    if effort is not None and model.get('efforts') and effort not in model['efforts']:
                        raise RequestError(400, 'unsupported_effort', '所选模型不支持此思考档位')
                if (isinstance(patch, dict) and patch.get("defaultPermission") == "danger-full-access"
                        and (self._header("X-Natsum-Intent") != "1" or self._header("Sec-Fetch-Site") not in ("same-origin", None))):
                    raise RequestError(403, "intent_required", "请在设置中确认完全权限")
                if isinstance(patch, dict) and "routeRules" in patch:
                    rules = patch["routeRules"]
                    if not valid_rules(rules):
                        raise RequestError(400, "invalid_route", "路由规则无效或重复")
                    prior = self.server.preferences.call({}, self.server.history)["values"].get("routeRules", [])
                    additions = [rule for rule in rules if rule not in prior]
                    if additions:
                        known = known_models(scoped, additions)
                        ready = {e["id"]:e["capabilities"] for e in catalog() if e["ready"]}
                        if 'pi' in ready:ready['natsum']=ready['pi']
                        from routing import task_requirements
                        for rule in additions:
                            kernel,needs=rule["executor"],task_requirements(rule["task"])
                            candidates=(caps for key,caps in ready.items() if kernel in ('model',key))
                            if ((rule["provider"],rule["model"]) not in known
                                    or not any(all(caps.get(key) is True for key in needs) for caps in candidates)):
                                raise RequestError(400, "invalid_route", "模型或执行器不可用，或不支持此任务")
                if isinstance(patch, dict) and ("subagentAllowedModels" in patch or "subagentDefaultModel" in patch):
                    selections = patch.get("subagentAllowedModels") or []
                    if not isinstance(selections, list):
                        raise RequestError(400, "invalid_model", "模型清单格式无效")
                    selections = selections + ([patch["subagentDefaultModel"]] if patch.get("subagentDefaultModel") else [])
                    if any(not isinstance(m, dict) or not isinstance(m.get("provider"), str) or not isinstance(m.get("model"), str)
                           for m in selections):
                        raise RequestError(400, "invalid_model", "子代理模型清单格式无效")
                    known = known_models(scoped, selections)
                    if any((m["provider"], m["model"]) not in known for m in selections):
                        raise RequestError(400, "invalid_model", "子代理模型不在本机目录")
                data = self.server.preferences.call(params, self.server.history,
                                                    validated_gloom_fields=validated_gloom_fields)
                account_fields={'gloom.providerFamilyDomain','gloom.providerFamilyConnectionSelections'}
                changed=set(patch or {}) | set(params.get('clearFields') or [])
                # The root account owner also owns the remote provisioning
                # lanes. Workspace-local settings cannot mutate this owner.
                if (changed & account_fields and not hasattr(self.server,'owner')
                        and self.server.local_features is not None):
                    try:self.server.local_features.provisioning_changed()
                    except ModelError as error:
                        # The preferences have already committed. Report a
                        # deferred sync without asking the client to replay it.
                        data={**data,'providerProvisioning':{'status':'deferred','errorCode':error.code}}
                if self.server.terminals and patch and patch.get("plugin.ui-sidebar-terminal") is False:
                    self.server.terminals.close_all()
            elif self.api_path == "/v1/natsum/history":
                if params.get('op')=='append' and isinstance(params.get('turn'),dict) and 'source' in params['turn']:
                    raise RequestError(403,'untrusted_extension_source','输入来源只能由桌面宿主登记')
                if params.get("op") not in ("list", "load", "append", "search", "appUsage","usageSnapshot","purge","title"):
                    raise RequestError(400, "invalid_request", "不支持此会话操作")
                if params.get("op")=="title" and (params.get("source")!="custom" or self._header("X-Natsum-Intent")!="1"):
                    raise RequestError(403,"intent_required","会话改名需要明确确认")
                if params.get("op")=="purge":
                    if self._header("X-Natsum-Intent")!="1":raise RequestError(403,"intent_required","永久删除需要明确确认")
                    if self.server.runs is not None and self.server.runs.has_active(params.get('sessionId')):
                        raise RequestError(409,'session_busy','运行中的会话不能删除')
                    if self.server.omlx:
                        with self.server.omlx.lock:
                            values=list(self.server.omlx.active.values())
                        if any(getattr(item[1] if isinstance(item,tuple) else item,"session_id",None)==params.get("sessionId") for item in values):raise RequestError(409,"session_busy","运行中的会话不能删除")
                if self.server.history is None:
                    raise RequestError(503, "history_disabled", "未开启本地历史记录")
                if params.get('op') in ('list','load','search'):
                    from native_history import read_history
                    data=read_history(self.server.history,params,self._native_services())
                else:
                    data = self.server.history.call(params)
                if params.get('op')=='purge' and self.server.runs is not None:self.server.runs.forget(data.get('removedRunIds',[]))
            elif self.api_path == "/v1/natsum/modes" and self.server.omlx is not None:
                if (params.get("op") == "permission" and params.get("value") == "danger-full-access"
                        and (self._header("X-Natsum-Intent") != "1" or self._header("Sec-Fetch-Site") not in ("same-origin", None))):
                    raise RequestError(403, "intent_required", "请在权限菜单中确认完全权限")
                data = self.server.modes.change(params, self.server.preferences.call({}, self.server.history)["values"])
            elif self.api_path == '/v1/natsum/remote':
                if params.get('op','status')!='status' and (self._header('X-Natsum-Client-Mode')=='web-remote-replayable' or self.headers.get_all('X-Natsum-Remote-Auth',[])):
                    raise RequestError(403,'desktop_only','请在电脑上管理 Pocket 绑定')
                if params.get('op','status')!='status' and self._header('X-Natsum-Intent')!='1':
                    raise RequestError(403,'intent_required','远控设置需要在工作台确认')
                if params.get('op') in ('enable','selection') and params.get('provider')=='DeekSuck':
                    model_id=params.get('model')
                    if not isinstance(model_id,str) or not any(m['id']==model_id and m['provider']=='DeekSuck' for m in models_for(scoped,'DeekSuck',model_id)):
                        raise RequestError(409,'remote_model_required','请选择当前账号的 DeekSuck 模型')
                data=self._remote().call(params,self.server.deeksuck,self._account_token())
            elif self.api_path == '/v1/natsum/runs':
                op=params.get('op','snapshot')
                if op=='snapshot' and not set(params)-{'op','sessionId','watch','requestId'}:
                    sid=params.get('sessionId')
                    if sid is not None and not isinstance(sid,str):raise RequestError(400,'invalid_session','会话标识无效')
                    watch=params.get('watch',False)
                    if type(watch) is not bool or watch and not sid:raise RequestError(400,'invalid_watch','实时快照需要指定会话')
                    rid=params.get('requestId')
                    if 'requestId' in params and (not watch or not isinstance(rid,str) or not 1<=len(rid)<=128):
                        raise RequestError(400,'invalid_watch','实时快照的请求标识无效')
                    if sid is None or watch:self._native_services()
                    data=self._runs().snapshot(sid,watch=watch,request_id=rid)
                elif op=='activity' and set(params)=={'op','sessionId'}:
                    data=self._native_services().projection.activity(params['sessionId'])
                elif op=='events' and not set(params)-{'op','requestId','after'}:
                    self._run_events(self._runs().events(params.get('requestId'),params.get('after',0)))
                    return
                # 会话消息排队：busy 输入入队、撤回、立即发送、拖拽排序与恢复自动派发。
                elif op=='enqueue' and not set(params)-{'op','sessionId','item'}:
                    item=params.get('item')
                    if isinstance(item,dict) and 'conversationQuotes' in item:self._native_services()
                    if isinstance(item,dict) and item.get('textAttachments'):
                        self._native_services().attachments.hydrate(params.get('sessionId'),item)
                    data=self._runs().enqueue(params.get('sessionId'),item,account_token=self._account_token(),
                        remote_client=bool(self.headers.get_all('X-Natsum-Remote-Auth',[]) or
                                           self._header('X-Natsum-Client-Mode')=='web-remote-replayable'))
                elif op=='queueCommand' and not set(params)-{'op','sessionId','type','commandId','clientId','payload','expectedRevision'}:
                    from queue_commands import validate
                    services=self._native_services()
                    command=validate(services,params)
                    data=self._runs().queue_command(command['sessionId'],command['type'],command['payload'],self._account_token(),
                        command_id=command['commandId'],client_id=command['clientId'],expected_revision=params.get('expectedRevision'),
                        remote_client=bool(self.headers.get_all('X-Natsum-Remote-Auth',[]) or
                                           self._header('X-Natsum-Client-Mode')=='web-remote-replayable'))
                    services._changed(command['sessionId'],'state')
                elif op=='dequeue' and not set(params)-{'op','queueItemId'}:
                    data=self._runs().dequeue(params.get('queueItemId'),account_token=self._account_token())
                elif op=='sendNow' and not set(params)-{'op','queueItemId'}:
                    data=self._runs().send_now(params.get('queueItemId'),account_token=self._account_token())
                elif op=='reorder' and not set(params)-{'op','queueItemId','beforeQueueItemId'}:
                    data=self._runs().reorder(params.get('queueItemId'),params.get('beforeQueueItemId'),account_token=self._account_token())
                elif op=='resume' and not set(params)-{'op','sessionId'}:
                    data=self._runs().resume(params.get('sessionId'),account_token=self._account_token())
                else:raise RequestError(400,'invalid_run_operation','运行记录操作无效')
            elif self.api_path.startswith("/v1/natsum/"):
                if self.server.omlx is None:
                    raise RequestError(503, "backend_unavailable", "本地模型服务尚未启用")
                if self.api_path == "/v1/natsum/models":
                    if params:
                        raise RequestError(400, "invalid_request", "Models 接口不接受参数")
                    data = {"models": scoped.models()}
                elif self.api_path == "/v1/natsum/chat/cancel":
                    if self.server.runs is not None:
                        data = self.server.runs.cancel(params.get('requestId'))
                    else:data = self.server.omlx.cancel(params)
                else:
                    turn=params.get('clientTurn')
                    if isinstance(turn,dict) and 'conversationQuotes' in turn:self._native_services()
                    if isinstance(turn,dict) and turn.get('textAttachments'):
                        self._native_services().attachments.hydrate(params.get('sessionId'),turn)
                    from queue_commands import submit_chat
                    from raw_mode_commands import chat_command
                    token=self._account_token()
                    mobile=bool(self.headers.get_all('X-Natsum-Remote-Auth',[]) or
                                self._header('X-Natsum-Client-Mode')=='web-remote-replayable')
                    result=chat_command(self,params,scoped,token,mobile)
                    if result is None:
                        result=submit_chat(self.server,params,scoped,account_token=token,remote_client=mobile)
                    elif result.get('control'):
                        # A mode switch has no model turn or resumable run.
                        frames=[{'kind':'mode',**result['mode']}]
                        if result.get('reply'):frames.append({'kind':'text','text':result['reply']})
                        frames.append({'kind':'done'})
                        self._run_events((f for f in frames),task=result['task'],mode=result['mode'],owned=False)
                        return
                    if result["owned"]:
                        self._run_events(_runs_of(self.server).events(result["requestId"]), result["executor"], result["task"], result.get("mode"))
                        return
                    active = result["active"]; stream = result["stream"]
                    try:
                        self.send_response(200)
                        self.send_header("Content-Type", "application/x-ndjson; charset=utf-8")
                        self.send_header("X-Natsum-Executor", active.executor)
                        self.send_header("X-Natsum-Task", result["task"])
                        self._mode_headers(turn_mode(active))
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("X-Content-Type-Options", "nosniff")
                        self.send_header("Access-Control-Allow-Origin", self.server.origin)
                        self.send_header("Vary", "Origin")
                        self.end_headers()
                        for frame in stream:
                            self.wfile.write((json.dumps(frame, ensure_ascii=True, separators=(",", ":")) + "\n").encode("utf-8"))
                            self.wfile.flush()
                    except (BrokenPipeError, ConnectionResetError):
                        active.cancel()
                    finally:
                        stream.close()
                        self.server.omlx.finish(params["requestId"], active)
                    return
            elif self.api_path == "/v1/workspace/info":
                if params:
                    raise RequestError(400, "invalid_request", "Workspace info accepts no parameters")
                data = {"root": self.server.workspace.root,
                        "defaultRoot": getattr(self.server, 'owner', self.server).workspace.root,
                        "omlxEnabled": bool(self.server.omlx),
                        "agentTools": {"modes": list(TOOL_MODES), "mcp": bool(self.server.mcp),
                                       "maxSteps": MAX_STEPS, "maxTotalSteps": MAX_TOTAL_STEPS, "maxDepth": MAX_DEPTH, "maxChildren": MAX_AGENTS}
                                      if self.server.omlx else None,
                        "executors": catalog() if self.server.omlx else [],
                        "terminalEnabled": bool(self.server.terminals), "modesEnabled": bool(self.server.omlx), "deeksuckEnabled": bool(self.server.deeksuck),
                        "deeksuckOrigin": (self.server.deeksuck.origin() if self.server.deeksuck else None),
                        "historyEnabled": bool(getattr(self.server, "history", None)), "runsEnabled":bool(self.server.history)}
            elif self.api_path == "/v1/files/readdir":
                data = self.server.workspace.readdir(params)
            else:
                data = self.server.workspace.read_text(params)
            self._response(200, {"value": data}, cors=True)
        except RequestError as error:
            self._response(error.status, {"error": {"code": error.code, "message": error.message}}, cors=authorized)
        except ModelError as error:
            details = getattr(error, 'data', None)
            self._response(error.status, {"error": {"code": error.code, "message": error.message,
                                                    **({'details': details} if details is not None else {})}}, cors=authorized)
        except AuthError as error:
            self._response(error.status, {"error": {"code": error.code, "message": error.message}}, cors=authorized)
        except OSError as error:
            code = "not_found" if error.errno == errno.ENOENT else "access_denied"
            self._response(404 if code == "not_found" else 403, {"error": {"code": code, "message": "Path unavailable or not permitted"}}, cors=authorized)
        finally:
            if admission is not None:
                admission.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Natsum local read-only file service")
    parser.add_argument("--workspace", required=True, help="Explicit authorized directory")
    parser.add_argument("--origin", required=True, help="Exact trusted local frontend origin, including port")
    parser.add_argument("--port", type=int, default=0, help="Loopback port (0 chooses an available port)")
    parser.add_argument("--frontend-dir", help="Optional prebuilt Natsum frontend asset directory")
    llm_root = Path(__file__).resolve().parents[4]
    parser.add_argument("--mcp-config", help="Local file containing MCP server definitions, requiring per-server activation")
    parser.add_argument("--enable-omlx", action="store_true", help="Enable the local oMLX bridge")
    parser.add_argument("--omlx-port", type=int, default=8000, help="oMLX loopback port")
    parser.add_argument("--omlx-settings", default=str(Path.home() / "AI/state/omlx/settings.json"), help="Read-only local oMLX settings")
    parser.add_argument("--model-catalog", default=str(llm_root / "configs/llm-catalog.json"), help="Read-only model catalog")
    parser.add_argument("--model-policy", default=str(llm_root / "configs/llm-client-policy.json"), help="Read-only model policy")
    parser.add_argument("--enable-deeksuck", action="store_true", help="Enable the optional local DeekSuck identity bridge")
    parser.add_argument("--deeksuck-port", type=int, default=8800, help="Fixed DeekSuck loopback port")
    parser.add_argument("--history-db", help="Optional private Natsum SQLite database outside the workspace")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535")
    workspace = Workspace(args.workspace)
    frontend = None
    try:
        if args.frontend_dir:
            frontend = Workspace(args.frontend_dir)
            check_fd = frontend._open(["natsum.html"], False)
            fs.close(check_fd)
        bridge = LocalModelServices(args.omlx_port, args.omlx_settings, args.model_catalog, args.model_policy) if args.enable_omlx else None
        account = DeekSuckBridge(args.deeksuck_port)
        server = Server(args.port, workspace, args.origin, frontend, bridge, account)
        server.data_root=os.environ.get("NATSUM_DATA_ROOT") or str(Path(args.history_db).parent if args.history_db else Path(__file__).resolve().parents[2]/"runtime")
        try:
            from update_agent import ensure_update_agent
            ensure_update_agent(server.data_root)
        except Exception:
            pass
        try:
            if bridge and frontend:
                server.mcp = McpBridge(workspace.root, config_path=args.mcp_config)
            if args.history_db:
                server.history = History(args.history_db, workspace.root, frontend.root if frontend else None)
            print(json.dumps({"host": "127.0.0.1", "port": server.server_address[1], "origin": server.origin,
                              "workspace": workspace.root}), flush=True)
            try:
                def terminate_service(_signum,_frame):
                    raise KeyboardInterrupt
                signal.signal(signal.SIGTERM,terminate_service)
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        finally:
            server.server_close()
            if server.remote is not None:server.remote.stop(revoke=True)
            if server.runs is not None:
                server.runs.close()
            if server.terminals:
                server.terminals.close()
            if server.workflow is not None:
                server.workflow.close()
            if server.history is not None:
                server.history.close()
            if server.local_features is not None:
                server.local_features.close()
            from embedded_deeksuck import stop
            stop()
    finally:
        if frontend is not None:
            frontend.close()
        workspace.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
