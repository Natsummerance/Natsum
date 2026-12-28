"""Workspace operations shared by the local agent, approvals and the editor."""
from __future__ import annotations

import difflib
import hashlib
import os
import host_fs as fs
import secrets
import selectors
import signal
import stat
import subprocess
import threading
import time

from terminal import AVAILABLE, policy

MAX_FILE = 512 * 1024
WRITE = {"write_file", "edit_file", "make_directory"}
LOCK = threading.RLock()


def func(name, description, properties, required=()):
    return {"name": name, "description": description, "parameters": {
        "type": "object", "properties": properties, "required": list(required), "additionalProperties": False}}


def string(description):
    return {"type": "string", "description": description}


PATH = string("Relative path inside this workspace, using / between directories")
READ_TOOLS = [
    func("list_files", "List files and directories in the workspace.", {"path": PATH}),
    func("read_file", "Read UTF-8 text. offset and length are bytes, not characters.",
         {"path": PATH, "offset": {"type": "integer", "minimum": 0},
          "length": {"type": "integer", "minimum": 1}}, ["path"]),
    func("search_files", "Search plain text in workspace files, returning matching lines with paths.",
         {"path": PATH, "query": string("Literal, case-insensitive search text")}, ["query"]),
]
if AVAILABLE:
    READ_TOOLS.append(func("inspect_shell", "Execute a read-only shell command in this workspace. Allowed commands include ls, cat, grep, wc, sed, head, tail, find, diff, pwd. No network or writes.",
                           {"command": string("Read-only command")}, ["command"]))
WRITE_TOOLS = [
    func("write_file", "Create or replace a UTF-8 text file using its full content. Do not use for partial edits.",
         {"path": PATH, "content": string("Complete new file text")}, ["path", "content"]),
    func("edit_file", "Replace one exact, unique contiguous passage. Read the file before editing it.",
         {"path": PATH, "old_text": string("Exact original text"), "new_text": string("Replacement text")},
         ["path", "old_text", "new_text"]),
    func("make_directory", "Create one directory in an existing parent.", {"path": PATH}, ["path"]),
]


def relative(workspace, path, *, root_ok=False):
    if not isinstance(path, str) or not path or path.startswith("/") or (fs.WINDOWS and os.path.splitdrive(path)[0]) or len(path) > 4096:
        raise ValueError("需要工作区相对路径")
    try:
        parts = workspace._components(path)
    except Exception as exc:
        raise ValueError("无效工作区路径") from exc
    if not parts and not root_ok:
        raise ValueError("需要指定文件名")
    if any(p.casefold() in (".git", ".natsum", ".ssh", ".gnupg") or p.casefold().startswith(".env") for p in parts):
        raise ValueError("不能通过代理工具操作私有配置")
    return parts


def lookup(workspace, parts):
    """Read consistently from one already-validated, non-symlink regular file."""
    try:
        fd = workspace._open(parts, False)
    except FileNotFoundError:
        return None, None, None
    try:
        info = fs.fstat(fd)
        if info.st_nlink != 1 or info.st_size > MAX_FILE or not stat.S_ISREG(info.st_mode):
            raise ValueError("写入只支持不超过 512 KiB 的普通单链接文本文件")
        with os.fdopen(fs.dup(fd), "rb") as handle:
            data = handle.read(MAX_FILE + 1)
        if len(data) > MAX_FILE or b"\0" in data:
            raise ValueError("文件过大或包含二进制数据")
        return data.decode("utf-8"), hashlib.sha256(data).hexdigest(), stat.S_IMODE(info.st_mode) & 0o777
    finally:
        fs.close(fd)


def prepare(workspace, name, args):
    parts = relative(workspace, args["path"])
    path = "/".join(parts)
    parent = workspace._open(parts[:-1], True)
    try:
        parent_id = fs.fstat(parent)
    finally:
        fs.close(parent)
    if name == "make_directory":
        return {"path": path, "directory": True, "parent": (parent_id.st_dev, parent_id.st_ino), "preview": "新建目录 " + path}
    old, digest, _ = lookup(workspace, parts)
    if name == "edit_file":
        text = args["old_text"]
        if not text or old is None or old.count(text) != 1:
            raise ValueError("未找到唯一匹配段落，请重新读取后提供更多上下文")
        new = old.replace(text, args["new_text"], 1)
    elif name == "write_file":
        new = args["content"]
    else:
        raise ValueError("无效文件操作")
    if not isinstance(new, str) or "\0" in new or len(new.encode()) > MAX_FILE:
        raise ValueError("只支持 512 KiB 以内的 UTF-8 文本")
    diff = difflib.unified_diff((old or "").splitlines(True), new.splitlines(True),
                                fromfile=path if old is not None else "/dev/null", tofile=path, n=3)
    preview = "".join(line if line.endswith("\n") else line + "\n\\ 文件末尾没有换行\n" for line in diff)
    # old 供原生权限弹窗的结构化差异块（write_approval_detail）渲染编辑前后对照；commit 不读它。
    return {"path": path, "parent": (parent_id.st_dev, parent_id.st_ino), "digest": digest,
            "content": new, "old": old, "preview": preview or ("内容没有改变" if old == new else "创建空文件")}


def commit(workspace, change, cancelled):
    parts = relative(workspace, change["path"])
    with LOCK:
        fd = workspace._open(parts[:-1], True)
        tmp = None
        try:
            current = fs.fstat(fd)
            if (current.st_dev, current.st_ino) != change["parent"] or cancelled.is_set():
                raise ValueError("操作已取消或父目录已变化")
            if change.get("directory"):
                fs.mkdir(parts[-1], mode=0o755, dir_fd=fd)
                return {"path": change["path"], "created": True}
            old, digest, mode = lookup(workspace, parts)
            if digest != change["digest"]:
                raise ValueError("文件在确认期间已修改，未覆盖，请重新读取")
            data = change["content"].encode()
            if old != change["content"]:
                stage = ".natsum-write-" + secrets.token_hex(14)
                f = fs.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL | fs.O_NOFOLLOW, 0o600, dir_fd=fd)
                tmp = stage
                with os.fdopen(f, "wb") as out:
                    out.write(data)
                    if mode is not None:
                        fs.fchmod(out.fileno(), mode)
                    out.flush()
                    os.fsync(out.fileno())
                if cancelled.is_set():
                    raise ValueError("操作已取消")
                if digest is None:
                    fs.link(stage, parts[-1], src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                else:
                    if lookup(workspace, parts)[1] != digest:
                        raise ValueError("文件发生变化，未覆盖")
                    fs.replace(stage, parts[-1], src_dir_fd=fd, dst_dir_fd=fd)
                    tmp = None
            return {"path": change["path"], "created": digest is None, "changed": old != change["content"],
                    "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
        finally:
            if tmp:
                try:
                    fs.unlink(tmp, dir_fd=fd)
                except FileNotFoundError:
                    pass
            fs.close(fd)


def inspect_shell(workspace, command, cancelled, settings):
    if not AVAILABLE or not isinstance(command, str) or not 1 <= len(command) <= 8192:
        raise ValueError("需要受支持的只读命令")
    limit = min(settings.get("maxOutputBytes", 64000), 128 * 1024)
    deadline = time.monotonic() + min(settings.get("timeoutMs", 120000), 600000) / 1000
    profile = policy("/dev/null") + '\n(allow file-write-data (subpath "/dev/fd"))'
    profile += r"""
(deny file-read* (regex #"/[.](git|natsum|ssh|gnupg)(/|$)" #"/[.]env[^/]*(/|$)"))
"""
    # Only stdin/stdout/stderr are inherited. No user dotfiles, tokens or login shell.
    proc = subprocess.Popen(["/usr/bin/sandbox-exec", "-D", "WORKSPACE=" + workspace.root, "-p", profile,
                             "/bin/bash", "--noprofile", "--norc", "-r", "-c", command],
                            cwd=workspace.root, env={"PATH": "/bin:/usr/bin", "HOME": "/var/empty", "LANG": "en_US.UTF-8"},
                            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    output = bytearray()
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while len(output) <= limit:
                if cancelled.is_set() or time.monotonic() >= deadline:
                    raise ValueError("命令取消或超过时限")
                if sel.select(0.1):
                    block = os.read(proc.stdout.fileno(), 8192)
                    if not block:
                        break
                    output.extend(block)
        if len(output) <= limit:
            while proc.poll() is None:
                if cancelled.wait(0.05) or time.monotonic() >= deadline:
                    raise ValueError("命令取消或超过时限")
        return {"output": output[:limit].decode("utf-8", "replace"), "truncated": len(output) > limit, "exitCode": proc.poll()}
    finally:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
        proc.stdout.close()


def read(workspace, name, args, cancelled, settings):
    if name == "inspect_shell":
        return inspect_shell(workspace, args["command"], cancelled, settings)
    parts = relative(workspace, args.get("path", "."), root_ok=name != "read_file")
    path = "/".join(parts) or "."
    if name == "list_files":
        entries = workspace.readdir({"path": path})
        return {"entries": [{"name": e["name"], "type": e["type"]} for e in entries[:400]], "truncated": len(entries) > 400}
    if name == "read_file":
        data = workspace.read_text({"path": path, "offset": args.get("offset", 0), "length": min(65536, args.get("length", 65536))})
        if data["isBinary"]:
            raise ValueError("只支持文本文件")
        return {k: data[k] for k in ("content", "offset", "bytesRead", "totalBytes", "truncated")}
    query = args["query"].casefold()
    if not query or len(query) > 512:
        raise ValueError("搜索词长度无效")
    pending, matches, scanned = [path], [], 0
    while pending and scanned < 1000 and len(matches) < 80 and not cancelled.is_set():
        folder = pending.pop()
        for entry in workspace.readdir({"path": folder}):
            item = os.path.relpath(entry["path"], workspace.root)
            if entry["type"] == "directory":
                if entry["name"] not in ("node_modules", "target", "dist", "__pycache__"):
                    pending.append(item)
                continue
            if scanned >= 1000 or len(matches) >= 80 or cancelled.is_set():
                break
            scanned += 1
            try:
                data = workspace.read_text({"path": item, "length": 65536})
            except OSError:
                continue
            if not data["isBinary"]:
                for n, line in enumerate(data["content"].splitlines(), 1):
                    if query in line.casefold():
                        matches.append({"path": item, "line": n, "text": line[:360]})
                        if len(matches) >= 80:
                            break
    return {"matches": matches, "filesScanned": scanned, "truncated": bool(pending) or scanned >= 1000 or len(matches) >= 80}
