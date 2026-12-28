"""Descriptor-relative reads for Gloom workflows, scoped to Natsum's selected workspace."""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from collections import deque
from contextlib import ExitStack

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "natsum-service"))
from service import Workspace
import host_fs as fs
import host_process
from host_platform import TARGET, CODEX_TRIPLE, EXE
from dumps_files import _rules, _ignored, _match, PRIVATE
from forge import Checkout
from omlx import ModelError
from workspace_tools import relative

# Gloom workflow-artifact-publish.ts' extension table. The local host transports files inline.
MIMES = {"csv": "text/csv", "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
         "gif": "image/gif", "htm": "text/html", "html": "text/html", "jpeg": "image/jpeg", "jpg": "image/jpeg",
         "json": "application/json", "markdown": "text/markdown", "md": "text/markdown", "pdf": "application/pdf",
         "png": "image/png", "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
         "svg": "image/svg+xml", "txt": "text/plain", "webp": "image/webp",
         "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
ARTIFACT_BYTES = 1024 * 1024
READ_BYTES = 512 * 1024
PRIVATE_FILES = {".netrc", ".npmrc", ".pypirc", ".git-credentials", ".gitconfig", ".password-store",
                 "credentials.json", "secrets.json", ".secrets", ".bash_history", ".zsh_history",
                 ".bashrc", ".zshrc", ".profile", ".gitmodules"}
_bundled_rg = (Path(__file__).resolve().parents[1] / "natsum-codex/node_modules"
               / ("@openai/codex-" + TARGET) / "vendor" / (CODEX_TRIPLE or "unsupported")
               / "codex-path" / ("rg" + EXE))
RG = (str(_bundled_rg),) if fs.WINDOWS else (str(_bundled_rg), "/usr/bin/rg", "/opt/homebrew/bin/rg", "/usr/local/bin/rg")


def private(parts):
    for part in parts:
        low = part.casefold()
        if (low in PRIVATE or low in PRIVATE_FILES or low.startswith((".env", "id_rsa", "id_ed25519", "id_ecdsa"))
                or low.endswith((".pem", ".key", ".p12", ".pfx", ".kdbx"))):
            return True
    return False


def parts_of(ws, raw):
    if fs.WINDOWS and isinstance(raw, str):
        raw = raw.replace("\\", "/")
        if raw.startswith("/") or (os.path.splitdrive(raw)[0] and not os.path.isabs(raw)):
            raise ValueError("文件路径无效")
    if not isinstance(raw, str) or not raw or any(c in raw for c in ("\0", "\\")):
        raise ValueError("文件路径无效")
    if os.path.isabs(raw):
        if ".." in raw.split("/") or os.path.normcase(os.path.commonpath([raw, ws.root])) != os.path.normcase(ws.root):
            raise ValueError("只能读取当前工作区内的文件")
        raw = os.path.relpath(raw, ws.root)
    parts = relative(ws, raw)
    if private(parts):
        raise ValueError("工作流不能读取私有配置或密钥")
    return parts


def file_fd(ws, parts):
    fd = ws._open(list(parts), False)
    if os.fstat(fd).st_nlink != 1:
        os.close(fd)
        raise ValueError("无法读取链接或共享到工作区外的文件")
    return fd


def read(ws, path, artifact):
    parts = parts_of(ws, path)
    with os.fdopen(file_fd(ws, parts), "rb") as h:
        limit = ARTIFACT_BYTES if artifact else READ_BYTES
        if os.fstat(h.fileno()).st_size > limit:
            raise ValueError("当前 Natsum 文件产物上限为 1 MiB" if artifact else "文本读取上限为 512 KiB")
        data = h.read(limit + 1)
        if len(data) > limit:
            raise ValueError("文件在读取时增长，已超过读取上限")
    if artifact:
        ext = Path(parts[-1]).suffix[1:].lower()
        return dict(base64=base64.b64encode(data).decode("ascii"), contentType=MIMES.get(ext, "application/octet-stream"))
    if b"\0" in data or not is_utf8(data):
        raise ValueError("文件不是 UTF-8 文本")
    return data.decode("utf8")


def is_utf8(data):
    try:
        data.decode("utf8")
        return True
    except UnicodeDecodeError:
        return False


def glob_parts(value):
    if not isinstance(value, str) or not value or len(value) > 4096 or value.startswith("/") or "\\" in value or "\0" in value or ".." in value.split("/"):
        raise ValueError("glob 必须是工作区相对模式")
    source = value.removeprefix("./")
    # Standard brace alternatives used by Gloom workflows, e.g. src/**/*.{ts,tsx}.
    patterns = [source]
    pending = True
    while pending:
        pending = False
        expanded = []
        for pattern in patterns:
            m = re.search(r"\{([^{}]+,[^{}]+)\}", pattern)
            if m:
                opts = m[1].split(",")
                if len(expanded) + len(opts) > 64:
                    raise ValueError("glob 的分支过多")
                expanded.extend(pattern[:m.start()] + option + pattern[m.end():] for option in opts)
                pending = True
            else:
                expanded.append(pattern)
        if len(expanded) > 64:
            raise ValueError("glob 的分支过多")
        patterns = expanded
    return [tuple(p.split("/")) for p in patterns]


class IgnoreReader:
    """Read ignore rules through the same guarded descriptors as other workflow files."""
    def __init__(self, workspace):
        self.workspace = workspace

    def read_text(self, params):
        with os.fdopen(file_fd(self.workspace, parts_of(self.workspace, params["path"])), "rb") as handle:
            data = handle.read(params["length"] + 1)
        binary = not is_utf8(data) or 0 in data
        return dict(content="" if binary else data.decode("utf8"), truncated=len(data) > params["length"], isBinary=binary)


def search_paths(ws, pattern):
    globs = glob_parts(pattern)
    reader = IgnoreReader(ws)
    queue = deque([((), ())])
    visited = 0
    while queue:
        parent, inherited = queue.popleft()
        entries = ws.readdir({"path": "/".join(parent) or ".", "includeHidden": True})
        rules = _rules(reader, entries, parent, inherited)
        for entry in entries:
            name = entry["name"]
            if entry.get("isSymbolicLink") or "\\" in name or private((name,)):
                continue
            path = (*parent, name)
            directory = entry["type"] == "directory"
            if _ignored(path, directory, rules):
                continue
            visited += 1
            if visited > 100000 or len(path) > 96:
                raise ValueError("工作区文件数量或目录层级超出搜索上限")
            if directory:
                queue.append((path, rules))
            elif any(_match(path if len(glob) > 1 else path[-1:], glob) for glob in globs):
                yield path


def grep_open_files(fds, rg, pattern, matches, cap, byte_cap, total):
    # Windows has no /dev/fd. Redirect the approved handle as rg's stdin.
    # Never make rg reopen a name that may have changed since validation.
    if fs.WINDOWS:
        fd, filename = next(iter(fds.items()))
        os.lseek(fd, 0, os.SEEK_SET)
        inputs, inherited = ["--no-filename", "-e", pattern, "--", "-"], {"stdin": fd}
    else:
        inputs = ["--with-filename", "--null", "-e", pattern, "--", *("/dev/fd/" + str(fd) for fd in fds)]
        inherited = {"pass_fds": tuple(fds), "stdin": subprocess.DEVNULL}
    args = [rg, "--no-config", "--color=never", "--no-heading", "--line-number", "--threads=1", *inputs]
    with host_process.spawn(args, **inherited, stdout=subprocess.PIPE, start_new_session=fs.WINDOWS,
                            stderr=subprocess.DEVNULL, env={"PATH": os.path.dirname(rg), "LC_ALL": "C"}) as proc:
        try:
            while True:
                data = proc.stdout.readline(byte_cap + 256)
                if not data:
                    break
                if len(data) > byte_cap:
                    raise ValueError("grep 命中内容超过 256 KiB，请缩小搜索范围")
                if fs.WINDOWS:
                    line = data
                else:
                    path, separator, line = data.partition(b"\0")
                    if not separator:
                        # rg can emit a binary-file notice after finding a late NUL.
                        continue
                    filename = fds[int(path.rsplit(b"/", 1)[1])]
                number, sep, text = line.partition(b":")
                if not sep or not number.isdigit():
                    continue
                raw_text = text.removesuffix(b"\n").removesuffix(b"\r")
                if b"\0" in raw_text or not is_utf8(raw_text):
                    continue
                match = dict(path=filename, line=int(number), text=raw_text.decode("utf8"))
                total += len(json.dumps(match, ensure_ascii=False, separators=(",", ":")).encode()) + (1 if matches else 0)
                if len(matches) >= cap or total > byte_cap:
                    raise ValueError("grep 超过 2000 条或 256 KiB，请缩小搜索范围")
                matches.append(match)
            if proc.wait() not in (0, 1):
                raise ValueError("ripgrep 正则表达式无效或文件无法读取")
        finally:
            if proc.poll() is None:
                proc.kill()
    return total


def search(ws, args, limits, grep=False):
    if not all(isinstance(arg, str) and len(arg) <= 8192 and "\0" not in arg for arg in args) or not args:
        raise ValueError("搜索参数无效")
    needle = args[0]
    glob = (args[1] if len(args) == 2 else "**/*") if grep else needle
    rg = next((p for p in RG if os.path.isfile(p) and os.access(p, os.X_OK)), None) if grep else None
    if grep and not rg:
        raise ValueError("本机缺少 ripgrep")
    found, total = [], 2
    paths = iter(search_paths(ws, glob))
    exhausted = False
    checked_regex = False
    while not exhausted:
        with ExitStack() as stack:
            fds = {}
            for _ in range(1 if grep and fs.WINDOWS else 32):
                parts = next(paths, None)
                if parts is None:
                    exhausted = True
                    break
                try:
                    fd = file_fd(ws, parts)
                except (FileNotFoundError, OSError, ValueError):
                    continue
                stack.callback(os.close, fd)
                path = "/".join(parts)
                if not grep:
                    found.append(path)
                    if len(found) > limits["globMaxFiles"]:
                        raise ValueError("glob 超过 2000 个文件，请缩小范围")
                elif b"\0" not in fs.pread(fd, 8192, 0):
                    fds[fd] = path
            if fds:
                checked_regex = True
                total = grep_open_files(fds, rg, needle, found, limits["grepMaxMatches"], limits["grepMaxSerializedBytes"], total)
    if grep and not checked_regex:
        with host_process.spawn([rg, "--no-config", "-e", needle, "-"], stdin=subprocess.DEVNULL,
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
            if proc.wait() not in (0, 1):
                raise ValueError("ripgrep 正则表达式无效")
    return sorted(found, key=(lambda v: (v["path"], v["line"])) if grep else None)


def git_path(ws, raw, *, missing=True):
    try:
        parts = parts_of(ws, raw)
        fd = file_fd(ws, parts)
        os.close(fd)
        return True
    except FileNotFoundError:
        return missing
    except (ValueError, OSError, ModelError):
        return False
    except Exception as e:
        if getattr(e, "code", None) in ("not_file", "outside_workspace", "invalid_path"):
            return False
        raise


def git_candidates(ws, repo, revision, *, wanted=".", untracked=False):
    """Ask Git for names and modes first. Content commands only receive approved files."""
    names, blocked = set(), set()
    indexed = repo.git("ls-files", "--stage", "-z", "--", wanted)
    tree = repo.git("ls-tree", "-r", "-z", revision, "--", wanted) if revision else b""
    for records in (indexed, tree):
        for row in records.split(b"\0"):
            if not row:
                continue
            header, raw = row.split(b"\t", 1)
            path = raw.decode()
            names.add(path)
            if header.split()[0] in (b"120000", b"160000"):
                blocked.add(path)
    if untracked:
        found = repo.git("ls-files", "--others", "--exclude-standard", "-z", "--", wanted)
        names.update(raw.decode() for raw in found.split(b"\0") if raw)
    return sorted(path for path in names - blocked if git_path(ws, path))


def path_batches(paths):
    batch, size = [], 0
    for path in paths:
        length = len(path.encode()) + 1
        if batch and size + length > (18000 if fs.WINDOWS else 96000):
            yield batch
            batch, size = [], 0
        batch.append(path)
        size += length
    if batch:
        yield batch


def git(ws, op, args, limits):
    try:
        directory = ws._open([".git"], True)
    except FileNotFoundError:
        raise ValueError("当前工作区根目录不是 Git 仓库") from None
    except OSError:
        raise ValueError("仅支持 Git 目录位于当前工作区内的仓库") from None
    try:
        return git_from_directory(ws, op, args, limits)
    finally:
        fs.close(directory)


def git_from_directory(ws, op, args, limits):
    repo = Checkout(ws)
    if op == "git-log":
        count = args[0] if args else limits["gitLogDefaultCount"]
        if type(count) is not int or not 1 <= count <= limits["gitLogMaxCount"]:
            raise ValueError("git.log 数量须为 1 至 100")
        return repo.git("log", "-n" + str(count), "--no-decorate", "--pretty=format:%H%x00%s%x00%an%x00%aI").decode() if repo.head else ""
    if op == "git-status":
        paths = git_candidates(ws, repo, repo.head, untracked=True)
        rows = ["# branch.head " + (repo.branch or "(detached)")]
        for batch in path_batches(paths):
            output = repo.git("status", "--porcelain=v2", "-z", "--untracked-files=all", "--no-renames",
                              "--ignore-submodules=all", "--", *batch)
            rows.extend(raw.decode() for raw in output.split(b"\0") if raw and not raw.startswith(b"#"))
        return "\0".join(rows) + "\0"
    base = args[0] if args else None
    if base is not None and (not isinstance(base, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/@^~-]*", base) or ".." in base):
        raise ValueError("Git 基准必须是一个有效引用，不能是范围或参数")
    if base is None:
        base_oid = repo.head or repo.git("hash-object", "-t", "tree", "--stdin").decode().strip()
    else:
        base_oid = repo.git("rev-parse", "--verify", "--end-of-options", base + "^{commit}").decode().strip()
    avoids = ["--no-ext-diff", "--no-textconv", "--no-renames", "--no-color", "--ignore-submodules=all"]
    wanted = "."
    if len(args) == 2 and args[1] is not None:
        if not isinstance(args[1], str) or args[1].startswith(("/", "-")):
            raise ValueError("Git 差异路径必须是工作区相对路径")
        wanted = "/".join(parts_of(ws, args[1]))
        if not git_path(ws, wanted):
            raise ValueError("只能查看工作区内普通文件的差异")
    paths = git_candidates(ws, repo, base_oid, wanted=wanted)
    if op == "git-changed-files":
        tracked = set()
        for batch in path_batches(paths):
            raw = repo.git("diff", *avoids, "--name-only", "-z", base_oid, "--", *batch)
            tracked.update(path.decode() for path in raw.split(b"\0") if path)
        if base is None:
            tracked.update(path for path in repo.untracked() if git_path(ws, path, missing=False))
        return sorted(tracked)
    chunks = []
    budget = limits["gitDiffMaxBytes"]
    for batch in path_batches(paths):
        data = repo.git("diff", *avoids, "--relative", base_oid, "--", *batch, cap=budget)
        chunks.append(data)
        budget -= len(data)
    return b"".join(chunks).decode("utf8")


def main(request):
    op, args, limits = request["op"], request["args"], request["limits"]
    counts = {"glob": (1, 1), "read": (1, 1), "grep": (1, 2), "artifact-file": (1, 1),
              "git-status": (0, 0), "git-log": (0, 1), "git-changed-files": (0, 1), "git-diff": (0, 2)}
    low, high = counts[op]
    if not isinstance(args, list) or not low <= len(args) <= high:
        raise ValueError("工作流读取操作的参数数量无效")
    ws = Workspace(request["root"])
    try:
        if op in ("read", "artifact-file"):
            return read(ws, args[0], op == "artifact-file")
        if op in ("grep", "glob"):
            return search(ws, args, limits, op == "grep")
        return git(ws, op, args, limits)
    finally:
        ws.close()


if __name__ == "__main__":
    try:
        reply = {"ok": True, "value": main(json.load(sys.stdin))}
    except (OSError, UnicodeError) as e:
        reply = {"ok": False, "message": "工作区文件不可用或不是 UTF-8 文本", "code": "DriverError"}
    except Exception as e:
        reply = {"ok": False, "message": str(e), "code": getattr(e, "code", "DriverError")}
    print(json.dumps(reply, separators=(",", ":"), ensure_ascii=False))
