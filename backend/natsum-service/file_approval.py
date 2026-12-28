"""An exact, single-use file operation for kernels with a fixed process sandbox.

Native tools keep their workspace. The owning turn can ask for one change
outside it without granting a directory, a new permission mode or an
unrestricted shell to the resident process.
"""
from contextlib import closing
import os
from pathlib import Path
import stat
import sys
from uuid import uuid4

from workspace_tools import READ_TOOLS, WRITE_TOOLS, WRITE, prepare, commit, read


TOOL = {
    "name": "request_file_change",
    "description": (
        "For a file OUTSIDE the workspace only. Ask the user to approve one exact UTF-8 write, "
        "unique text replacement or directory creation. Use an absolute non-symlink target and "
        "an existing parent. Never use a shell or a wider sandbox to retry an outside change. "
        "Use the native file tools for files inside the workspace."
    ),
    "inputSchema": {
        "type": "object", "additionalProperties": False, "required": ["action", "path"],
        "properties": {
            "action": {"enum": ["write", "edit", "mkdir"], "type": "string"},
            "path": {"type": "string", "description": "Exact absolute destination"},
            "content": {"type": "string", "description": "New file text for write, replacement text for edit"},
            "old_text": {"type": "string", "description": "Exact, unique passage for edit only"},
        },
    },
    "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False},
}


def available(active):
    context = getattr(active, "runtime_context", None) or {}
    return bool(context.get("workspace") and not context.get("planMode")
                and not getattr(active, "live_plan", False)
                and not context.get("parentWorkflowSession")
                and (context.get("permission") == "workspace-write"
                     or context.get("permission") == "read-only" and context.get("manualApproval") is True))


# Codex uses the shell for file access. If Linux explicitly refuses user
# namespaces, keep these existing Natsum operations on the native MCP path.
WORKSPACE_TOOLS = {"workspace_" + fn["name"]: fn for fn in (*READ_TOOLS, *WRITE_TOOLS)
                   if fn["name"] != "inspect_shell"}


def workspace_tools(active):
    for name, fn in WORKSPACE_TOOLS.items():
        write = fn["name"] in WRITE
        if not write or available(active):
            yield {"name": name, "description": fn["description"], "inputSchema": fn["parameters"],
                   "annotations": {"readOnlyHint": not write, "openWorldHint": False}}


def workspace_call(active, tool, args, current):
    from agents import approval_denial, validate, write_approval_detail
    from service import Workspace

    if active is None or active.cancelled.is_set() or current() is not active:
        raise ValueError("当前回合已经结束")
    context = active.runtime_context
    fn = WORKSPACE_TOOLS[tool]
    validate(fn, args)
    name = fn["name"]
    with closing(Workspace(context["workspace"])) as scope:
        if name not in WRITE:
            return read(scope, name, args, active.cancelled, {})
        if not available(active):
            raise ValueError("当前会话不允许修改工作区")
        change = prepare(scope, name, args)
        if context["permission"] == "read-only":
            agent = active.agent
            event = {"id": uuid4().hex, "name": name, "summary": change["path"]}
            decision = agent.server.approvals.wait(agent, event, change["preview"],
                                                    detail=write_approval_detail(name, args, change))
            if not decision["allow"]:
                raise ValueError(approval_denial("写入操作", decision))
        if active.cancelled.is_set() or current() is not active or not available(active):
            raise ValueError("当前授权已经失效")
        return commit(scope, change, active.cancelled)


def _canonical(path):
    path = path.resolve(strict=path.exists())
    if os.name == "nt" and "~" in str(path):
        # Some volumes keep the short spelling even after resolving a
        # handle. Expand the existing part before comparing or displaying
        # a target, including the parent of a file that is about to be made.
        import ctypes
        existing = path if path.exists() else path.parent
        buf = ctypes.create_unicode_buffer(32768)
        size = ctypes.windll.kernel32.GetLongPathNameW(str(existing), buf, len(buf))
        if not 0 < size < len(buf):
            raise ValueError("无法核对 Windows 文件路径")
        path = Path(buf.value) / path.relative_to(existing)
    return path


def _visible_path(raw):
    return (isinstance(raw, str) and len(raw) <= 4096 and bool(raw.strip())
            and not any(ord(c) < 32 or 0x202a <= ord(c) <= 0x202e or 0x2066 <= ord(c) <= 0x2069 for c in raw))


def _target(raw, context):
    if not _visible_path(raw):
        raise ValueError("需要完整的绝对文件路径")
    path = Path(raw)
    if not path.is_absolute() or not path.name or ".." in path.parts:
        raise ValueError("请提供不含 .. 的绝对文件路径")
    if os.name == "nt":
        if (len(path.drive) != 2 or not path.drive[0].isalpha() or path.drive[1] != ":"
                or any(":" in part or part.endswith((" ", ".")) or
                       (os.path.isreserved(part) if hasattr(os.path,"isreserved") else Path(part).is_reserved())
                       for part in path.parts[1:])):
            raise ValueError("不支持网络路径、设备或备用数据流")
    elif "\\" in raw:
        raise ValueError("路径中不能含有反斜线")
    # macOS 公共临时目录在 /private 下，统一向用户显示真实路径。
    if sys.platform == "darwin" and path.parts[1] in ("tmp", "var"):
        alias = Path("/") / path.parts[1]
        if alias.resolve() == Path("/private") / path.parts[1]:
            path = Path("/private").joinpath(*path.parts[1:])
    for item in (*reversed(path.parents), path):
        try:
            info = item.lstat()
        except FileNotFoundError:
            if item == path:
                break
            raise ValueError("目标父目录必须存在") from None
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError("不能通过符号链接或重解析点写入，请提供真实路径")
        if item == path and (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1):
            raise ValueError("只支持普通单链接文件")
    # Windows TEMP often contains a legal 8.3 directory alias. Expand it
    # only after checking every original component for reparse points.
    # Apply all privacy and workspace checks to the long spelling as well.
    original = path
    if os.name == "nt":
        path = _canonical(path)
        if not _visible_path(str(path)):
            raise ValueError("需要完整的绝对文件路径")
    private = {".git", ".natsum", ".ssh", ".gnupg", ".codex", ".claude", ".pi", ".loop", ".dsh", "keychains"}
    if any(part.casefold() in private or part.casefold().startswith(".env") for part in (*original.parts, *path.parts)):
        raise ValueError("不允许修改私有配置")
    for key in ("workspace", "profile", "dataRoot"):
        if context.get(key) and path.is_relative_to(_canonical(Path(context[key]))):
            raise ValueError("工作区请使用内核自带工具，不能通过单次授权改写私有数据")
    if path.parent.resolve(strict=True) != path.parent:
        raise ValueError("目标路径已改变")
    return path


def request_change(active, arguments, current):
    from agents import approval_denial, write_approval_detail
    from service import Workspace

    agent = getattr(active, "agent", None)
    if not available(active) or agent is None or active.cancelled.is_set() or current() is not active:
        raise ValueError("当前回合无法请求文件修改")
    if not isinstance(arguments, dict) or not all(isinstance(v, str) for v in arguments.values()):
        raise ValueError("文件操作参数有误")
    action = arguments.get("action")
    required = {"write": {"content"}, "edit": {"content", "old_text"}, "mkdir": set()}
    if action not in required or set(arguments) != required[action] | {"path", "action"}:
        raise ValueError("文件操作参数有误")
    context = active.runtime_context
    target = _target(arguments["path"], context)
    operation = {"write": "write_file", "edit": "edit_file", "mkdir": "make_directory"}[action]
    args = {"path": target.name}
    if action == "edit":
        args.update(old_text=arguments["old_text"], new_text=arguments["content"])
    if action == "write":
        args["content"] = arguments["content"]
    # 只保留待核准的单文件差异。期间没有持有目录句柄或扩大内核权限。
    with closing(Workspace(str(target.parent))) as scope:
        if Path(scope.root) != target.parent:
            raise ValueError("目标父目录已改变")
        change = prepare(scope, operation, args)
    verb = {"write": "写入", "edit": "编辑", "mkdir": "创建目录"}[action]
    event = {"id": uuid4().hex, "name": operation, "summary": f"工作区外 · {verb} {target}"}
    detail = write_approval_detail(operation, args, {**change, "path": str(target)})
    decision = agent.server.approvals.wait(agent, event, change["preview"], detail=detail)
    if not decision["allow"]:
        raise ValueError(approval_denial("工作区外操作", decision))
    if (active.cancelled.is_set() or current() is not active or not available(active)
            or _target(arguments["path"], context) != target):
        raise ValueError("审批已过期或目标路径已改变")
    with closing(Workspace(str(target.parent))) as scope:
        if Path(scope.root) != target.parent:
            raise ValueError("目标父目录已改变")
        result = commit(scope, change, active.cancelled)
    return {**result, "path": str(target)}
