"""Read-only adapter for Dumps experimental/client-ui-forge local-diff.ts.

No repo discovery above the selected directory, fetch, shell, Git writes,
remote calls, or user-selected executables. Only local Git metadata is used.
"""
from __future__ import annotations

import hashlib
import json
import os
import host_fs as fs
from pathlib import Path
import re
import shutil
import sys
import stat
import subprocess
import host_process
import time

from omlx import ModelError

MAX_BYTES = 2 * 1024 * 1024
MAX_FILE = 512 * 1024
MAX_FILES = 750
MAX_UNTRACKED = 100
MAX_LINES = 60000
GIT = os.environ.get('NATSUM_GIT') or ("/Library/Developer/CommandLineTools/usr/bin/git"
    if sys.platform == "darwin" else shutil.which('git') or '')
SANDBOX = "/usr/bin/sandbox-exec"
# Like terminal.py, limit reads to the workspace and the system runtime.
# No write, network, child process, user profile, or arbitrary executable access.
PROFILE = """(version 1)
(deny default)
(import "system.sb")
(allow file-read* (subpath (param "WORKSPACE"))
       (literal (param "GIT")) (subpath "/Library/Developer/CommandLineTools/usr/lib")
       (subpath "/System/Library") (subpath "/usr/lib") (subpath "/usr/share")
       (literal "/dev/null") (literal "/dev/urandom"))
(allow file-map-executable (literal (param "GIT")))
(allow process-exec (literal (param "GIT")))
(allow sysctl-read)
(allow file-read-metadata (literal "/") (literal "/usr") (literal "/dev"))
"""
DIFF = ("diff", "--no-ext-diff", "--no-textconv", "--no-color", "--no-relative", "--submodule=short",
        "--ignore-submodules=dirty", "--src-prefix=a/", "--dst-prefix=b/", "-M", "-l250")
SHA = re.compile(r"(?:[a-f0-9]{40}|[a-f0-9]{64})\Z")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def error(message, status=400):
    return ModelError(status, "forge_read", message)


def too_large():
    return error("变更超出本地预览上限，请先缩小比较范围", 413)


def decode(data):
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise error("该文件名或内容不是 UTF-8 文本，无法预览", 422) from exc


def safe_path(path):
    if (not isinstance(path, str) or not path or "\x00" in path or "\\" in path or
            any(p in ("", ".", "..") or p.casefold() == ".git" for p in path.split("/"))):
        raise error("只允许查看工作区内的变更文件", 403)
    return path


def layer(path):
    # Dumps has three review layers. Keep tests separate in the original filter.
    name = path.lower()
    if re.search(r"(^|/)(__tests__|tests?|specs?)/|(^|[._/-])(test|spec)[._-]", name):
        return "test"
    if name.endswith((".d.ts", ".h", ".hpp", ".graphql", ".proto", ".pyi", ".idl")):
        return "interface"
    return "implementation"


def file_row(path, status, body, hunks, *, binary=False, previous=None, untracked=False, oversized=False, submodule=False):
    additions = sum(line.startswith("+") for h in hunks for line in h["lines"])
    deletions = sum(line.startswith("-") for h in hunks for line in h["lines"])
    digest = hashlib.sha256(path.encode() + b"\0" + body).hexdigest()[:32]
    return dict(path=path, previousPath=previous, status=status, binary=binary, oversized=oversized,
                untracked=untracked, submodule=submodule, additions=additions, deletions=deletions,
                hunks=hunks, layer=layer(path), digest=digest)


def parse_patch(data):
    """Pair Git's raw NUL-delimited paths with hunks, even for quoted file names."""
    if not data:
        return []
    if data.count(b"\n") > MAX_LINES:
        raise too_large()
    raw, _, patches = data.partition(b"\0\0")
    parts = iter(raw.split(b"\0"))
    headers = []
    for header in parts:
        fields = header.split()
        if len(fields) != 5 or not fields[4] or fields[4][:1] not in (b"A", b"D", b"M", b"T", b"R"):
            raise error("暂不支持含未解决合并冲突的差异", 409)
        code = fields[4][:1]
        before = safe_path(decode(next(parts, b"")))
        after = safe_path(decode(next(parts, b""))) if code == b"R" else before
        status = {b"A": "added", b"D": "deleted", b"R": "renamed"}.get(code, "modified")
        headers.append((after, before if code == b"R" else None, status, b"160000" in (fields[0][1:], fields[1])))
        if len(headers) > MAX_FILES:
            raise too_large()
    sections = re.split(rb"(?m)^diff --git ", patches)[1:]
    if len(sections) != len(headers):
        raise error("Git 差异在读取期间发生变化，请刷新", 409)
    files = []
    for (path, previous, status, submodule), body in zip(headers, sections):
        binary = b"\nBinary files " in body or b"\nGIT binary patch\n" in body
        hunks = []
        if not binary:
            try:
                lines = body.decode("utf-8").removesuffix("\n").split("\n")
            except UnicodeDecodeError:
                binary, lines = True, []
            for line in lines:
                match = HUNK.match(line)
                if match:
                    old, deleted, new, added = (1 if n is None else int(n) for n in match.groups())
                    # Match the upstream jsdiff parsePatch one-based empty-side convention.
                    hunks.append(dict(oldStart=old + (deleted == 0), oldLines=deleted,
                                      newStart=new + (added == 0), newLines=added, lines=[]))
                elif hunks and line.startswith((" ", "+", "-", "\\")):
                    hunks[-1]["lines"].append(line)
        files.append(file_row(path, status, body, hunks, binary=binary, previous=previous, submodule=submodule))
    return files


class Checkout:
    def __init__(self, workspace):
        self.workspace = workspace
        self.root = workspace.root
        # Git canonicalizes every ancestor of the worktree. Grant metadata
        # for exactly those directories without exposing their contents.
        parents = " ".join("(literal " + json.dumps(str(path), ensure_ascii=False) + ")" for path in Path(self.root).parents)
        self.profile = PROFILE + "(allow file-read-metadata " + parents + ")\n"
        self.deadline = time.monotonic() + 7
        self.flags = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false",
                      "-c", "core.quotePath=false", "-c", "core.attributesFile=/dev/null", "-c", "core.excludesFile=/dev/null",
                      "-c", "core.preloadIndex=false", "-c", "log.showSignature=false", "-c", "protocol.allow=never"]
        required = (GIT, SANDBOX) if sys.platform == 'darwin' else (GIT,)
        if not all(os.path.isfile(path) and os.access(path, os.X_OK) for path in required):
            raise error("Git 预览组件尚未就绪，请修复 Natsum 安装", 503)
        self.flags.extend(['-c', 'core.hooksPath=' + os.devnull,
                           '-c', 'core.attributesFile=' + os.devnull,
                           '-c', 'core.excludesFile=' + os.devnull])
        # Like Dumps diffFilterOverrides, disable clean/process drivers before
        # asking Git to inspect any working-tree content. The OS denies exec too.
        config = self.git("config", "--null", "--name-only", "--get-regexp", r"^filter\.", allowed=(0, 1))
        for key in decode(config).split("\0"):
            if not key.endswith((".clean", ".process", ".required")):
                continue
            name = key.rsplit(".", 1)[0]
            if len(name) > 256 or len(self.flags) > 1024 or any(c in name for c in "\n\r="):
                raise error("此仓库的 Git 过滤器配置无法安全读取", 422)
            self.flags.extend(["-c", name + ".clean=", "-c", name + ".process=", "-c", name + ".required=false"])
        self.branch = decode(self.git("symbolic-ref", "--quiet", "--short", "HEAD", allowed=(0, 1))).strip() or None
        self.head = decode(self.git("rev-parse", "--verify", "--quiet", "HEAD^{commit}", allowed=(0, 1))).strip() or None
        self.refs = {}
        self.default = None
        for line in decode(self.git("for-each-ref", "--sort=-committerdate", "--format=%(refname)%00%(objectname)%00%(symref)",
                                    "refs/heads/", "refs/remotes/")).splitlines():
            ref, oid, sym = line.split("\0")
            if sym:
                if ref == "refs/remotes/origin/HEAD" or (ref.endswith("/HEAD") and not self.default):
                    self.default = sym
            elif SHA.fullmatch(oid):
                self.refs[ref] = oid

    def git(self, *args, allowed=(0,), cap=MAX_BYTES):
        env = {"PATH": "/usr/bin:/bin", "HOME": "/var/empty", "LC_ALL": "C", "GIT_CONFIG_GLOBAL": "/dev/null",
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_ATTR_NOSYSTEM": "1", "GIT_TERMINAL_PROMPT": "0",
               "GIT_OPTIONAL_LOCKS": "0", "GIT_LITERAL_PATHSPECS": "1", "GIT_NO_LAZY_FETCH": "1",
               "GIT_ALLOW_PROTOCOL": "", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_WORK_TREE": self.root,
               "GIT_DIR": os.path.join(self.root, ".git")}
        cmd = [GIT, "--no-pager", *self.flags, *args]
        if sys.platform == 'darwin':
            cmd = [SANDBOX, "-D", "WORKSPACE=" + self.root, "-D", "GIT=" + GIT, "-p", self.profile, *cmd]
        else:
            env.update(PATH=os.path.dirname(GIT), GIT_CONFIG_GLOBAL=os.devnull,
                       HOME=os.path.join(self.root, '.git', '.natsum-empty-home'),
                       GIT_CONFIG_NOSYSTEM='1', GIT_PAGER='', GIT_ASKPASS='', GIT_FLUSH='1')
        data = bytearray()
        try:
            with host_process.spawn(cmd, cwd=self.root, env=env, stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as child:
                try:
                    while True:
                        left = self.deadline - time.monotonic()
                        if left <= 0 or not host_process.readable(child.stdout, left):
                            raise error("Git 读取超时，请稍后重试", 504)
                        chunk = os.read(child.stdout.fileno(), 65536)
                        if not chunk:
                            break
                        data.extend(chunk)
                        if len(data) > cap:
                            raise too_large()
                    status = child.wait(timeout=max(0, self.deadline - time.monotonic()))
                finally:
                    if child.poll() is None:
                        child.kill()
        except subprocess.TimeoutExpired as exc:
            raise error("Git 读取超时，请稍后重试", 504) from exc
        except OSError as exc:
            raise error("无法启动本机只读 Git 服务", 503) from exc
        if status not in allowed:
            raise error("无法在只读沙盒中读取 Git 仓库，请检查当前分支和仓库状态", 409)
        return bytes(data)

    def ref(self, name):
        if not isinstance(name, str) or name not in self.refs:
            raise error("所选分支不存在，请刷新", 404)
        return self.refs[name]

    def compare(self, head=None, base=None):
        tip = self.head if head is None else self.ref(head)
        if base is None and head is None and self.default in self.refs:
            base = self.default
        if not tip:
            empty = decode(self.git("hash-object", "-t", "tree", "--stdin")).strip()
            return empty, "空树", None
        other = self.ref(base) if base is not None else self.head
        label = base.split("/", 2)[-1] if base is not None else "HEAD"
        if not other or tip == other:
            return tip, label, tip
        fork = decode(self.git("merge-base", other, tip, allowed=(0, 1))).strip()
        if not fork:
            raise error("所选分支没有共同祖先", 409)
        return fork, label, tip

    def commits(self, fork, tip):
        if not tip or fork == tip:
            return {"headSha": tip or "", "commits": [], "truncated": False}
        rows = self.git("log", "-101", "--no-decorate", "--format=%H%x00%P%x00%an%x00%aI%x00%s%x00",
                        fork + ".." + tip, "--").split(b"\0\n")
        commits = []
        for row in rows[:100]:
            if not row:
                continue
            sha, parents, author, date, title = decode(row).split("\0", 4)
            commits.append(dict(sha=sha, parent=parents.split(" ")[0] or None, author=author or None,
                                authoredAt=date, title=title))
        return {"headSha": tip, "commits": commits[::-1], "truncated": len(rows) > 101}

    def comparison(self, scope):
        if not isinstance(scope, dict) or set(scope) - {"kind", "commits", "head", "base"}:
            raise error("无效的变更范围")
        kind = scope.get("kind")
        head = scope.get("head")
        if head is not None and kind != "branch":
            raise error("其他分支仅支持已提交的分支比较", 409)
        if kind == "unstaged":
            return [], None, None
        if kind in ("staged", "uncommitted"):
            oid = self.head or decode(self.git("hash-object", "-t", "tree", "--stdin")).strip()
            return (["--cached", oid], None, "") if kind == "staged" else ([oid], None, None)
        if kind != "branch":
            raise error("未知的变更范围")
        fork, label, tip = self.compare(head, scope.get("base"))
        commits = scope.get("commits")
        if commits is not None:
            if not isinstance(commits, dict) or set(commits) != {"from", "to"}:
                raise error("无效的提交范围")
            options = self.commits(fork, tip)["commits"]
            ids = [c["sha"] for c in options]
            if commits["from"] not in ids or commits["to"] not in ids:
                raise error("提交不在当前分支的可见范围内")
            a, b = ids.index(commits["from"]), ids.index(commits["to"])
            if a > b or any(options[i]["parent"] != ids[i - 1] for i in range(a + 1, b + 1)):
                raise error("请选择连续的提交")
            return [options[a]["parent"] or fork, ids[b]], label, ids[b]
        return ([fork, tip], label, tip) if head else ([fork], label, None)

    def read_working(self, path, cap):
        fd = self.workspace._open(safe_path(path).split("/"), False)
        try:
            if os.fstat(fd).st_size > cap:
                return None
            content = os.read(fd, cap + 1)
            return content if len(content) <= cap else None
        finally:
            os.close(fd)

    def untracked(self):
        entries = self.git("ls-files", "-z", "--others", "--exclude-standard").split(b"\0")
        return [decode(name) for name in entries if name]

    def diff(self, scope):
        args, base, revision = self.comparison(scope)
        patch = self.git(*DIFF, "--raw", "-z", "--patch", "--unified=3", *args, "--")
        files = parse_patch(patch)
        omitted = 0
        if revision is None:
            paths = self.untracked()
            omitted = max(0, len(paths) - MAX_UNTRACKED)
            budget = MAX_BYTES - len(patch)
            lines = MAX_LINES - patch.count(b"\n")
            for path in paths[:MAX_UNTRACKED]:
                if len(files) >= MAX_FILES:
                    omitted += 1
                    continue
                try:
                    if path.endswith("/") or not fs.regular_file_at(self.workspace.fd, path):
                        omitted += 1
                        continue
                    data = self.read_working(path, min(MAX_FILE, budget))
                except OSError:
                    omitted += 1
                    continue
                binary, hunks = False, []
                if data is not None:
                    budget -= len(data)
                    try:
                        binary = b"\0" in data[:8000]
                        text = "" if binary else data.decode("utf-8")
                    except UnicodeDecodeError:
                        binary, text = True, ""
                    if text:
                        added = text.removesuffix("\n").split("\n")
                        if len(added) > lines:
                            data = None
                        else:
                            lines -= len(added)
                            hunks = [dict(oldStart=1, oldLines=0, newStart=1, newLines=len(added),
                                          lines=["+" + line for line in added] +
                                          ([] if text.endswith("\n") else ["\\ No newline at end of file"]))]
                files.append(file_row(path, "added", data or b"", hunks, untracked=True, binary=binary, oversized=data is None))
        return dict(base=base, files=files, omitted=omitted)

    def text(self, scope, path):
        path = safe_path(path)
        args, _, revision = self.comparison(scope)
        names = self.git(*DIFF, "--name-only", "-z", *args, "--", path).split(b"\0")
        changed = path.encode() in names
        if not changed and (revision is not None or path not in self.untracked()):
            raise error("文件不在当前变更中", 404)
        if revision is None:
            try:
                data = self.read_working(path, MAX_FILE)
            except OSError as exc:
                raise error("变更文件已移除或不是可读取的普通文件", 404) from exc
        else:
            data = self.git("cat-file", "blob", revision + ":" + path, cap=MAX_FILE)
        if data is None:
            raise too_large()
        if b"\0" in data[:8000]:
            raise error("二进制文件不提供文本预览", 422)
        return decode(data)

    def bases(self, head, query):
        if not isinstance(query, str) or len(query) > 256:
            raise error("无效的分支筛选")
        _, label, _ = self.compare(head)
        result = dict(automatic={"name": label, "worktree": False}, local=[], remote=[])
        for ref in self.refs:
            name = ref.split("/", 2)[-1]
            group = result["local" if ref.startswith("refs/heads/") else "remote"]
            if query.casefold() in name.casefold() and len(group) < 100:
                group.append({"ref": ref, "name": name})
        return result


def forge_request(workspace, params):
    operations = {"follow": set(), "localDiff": {"scope"}, "localText": {"scope", "path"},
                  "diffBases": {"head", "query"}, "localCommits": {"head", "base"}}
    op = params.get("op") if isinstance(params, dict) else None
    if not isinstance(op, str) or op not in operations or set(params) - {"op"} - operations[op]:
        raise error("仅支持本地 Git 只读变更和差异预览")
    panel = dict(directory=workspace.root, checkout={"state": "none"}, repository=None, readiness=None,
                 changeRequests=[], local=None, worktree=dict(editable=False, blocker=None, namePrefix="",
                 request=None, created=None, creation=None, failure=None, missing=None, restoration=None, waiting=None))
    try:
        gitdir = Path(workspace.root) / ".git"
        if not gitdir.exists():
            if op == "follow":
                return panel
            raise error("当前工作区根目录没有 Git 仓库", 409)
        if gitdir.is_symlink() or (fs.WINDOWS and gitdir.is_junction()) or not gitdir.is_dir():
            raise error("为保持工作区隔离，暂不读取外部 Git 目录或链接工作树", 403)
        repo = Checkout(workspace)
        if op == "follow":
            panel["checkout"] = {"state": "ready", "checkout": dict(root=workspace.root, branch=repo.branch,
                                   linked=False, commit=repo.head[:7] if repo.head else None)}
            try:
                diff = repo.diff({"kind": "branch"})
                panel["local"] = dict(base=diff["base"], files=[{k: row[k] for k in ("path", "additions", "deletions", "binary")}
                                                               for row in diff["files"]])
            except ModelError:
                # The original row still opens scoped changes when the branch total is unavailable.
                pass
            return panel
        if op == "localDiff":
            return repo.diff(params.get("scope"))
        if op == "localText":
            return repo.text(params.get("scope"), params.get("path"))
        if op == "diffBases":
            return repo.bases(params.get("head"), params.get("query", ""))
        return repo.commits(*repo.compare(params.get("head"), params.get("base"))[::2])
    except ModelError as exc:
        if op != "follow":
            raise
        panel["checkout"] = {"state": "failed", "message": exc.message}
        return panel
