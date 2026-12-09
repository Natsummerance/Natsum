"""Workspace-only counterpart to Dumps api/workspace-files/src/search.ts.

Use the existing descriptor-relative directory walker. Search ordinary entry
names, never file bodies. Only workspace-local ignore rules are read.
"""
from __future__ import annotations

from collections import deque
from fnmatch import fnmatchcase
import time

from omlx import ModelError

MAX_RESULTS = 512
MAX_ENTRIES = 100_000
MAX_RULES = 1024
# A visible dotfile preference does not grant access to VCS internals, account
# state, or the private session stores of other clients.
PRIVATE = frozenset((".git", ".svn", ".hg", ".bzr", ".jj", ".sl", ".ssh", ".gnupg",
                     ".aws", ".azure", ".kube", ".docker", ".config", ".local", ".keychains",
                     ".codex", ".claude", ".pi", ".dumps", ".natsum", ".private"))
IGNORE_FILES = (".gitignore", ".ignore", ".rgignore")


def _match(parts, pattern):
    """Component-wise wildcard matching. A complete ** component may span directories."""
    if "**" not in pattern:
        return len(parts) == len(pattern) and all(fnmatchcase(part, glob) for part, glob in zip(parts, pattern))
    positions = {0}
    for glob in pattern:
        if not positions:
            return False
        if glob == "**":
            positions = range(min(positions), len(parts) + 1)
        else:
            positions = {i + 1 for i in positions if i < len(parts) and fnmatchcase(parts[i], glob)}
    return len(parts) in positions


def _ignored(parts, directory, rules):
    for depth, glob, anchored, dirs_only, negate in reversed(rules):
        if dirs_only and not directory:
            continue
        if _match(parts[depth:] if anchored else parts[-1:], glob):
            return not negate
    return False


def _rules(workspace, entries, parents, inherited):
    found = {entry["name"]: entry for entry in entries if entry["type"] == "file" and not entry.get("isSymbolicLink")}
    extra = []
    for name in IGNORE_FILES:
        if name not in found:
            continue
        doc = workspace.read_text({"path": found[name]["path"], "length": 65536})
        if doc["truncated"] or doc["isBinary"]:
            raise ValueError("unreadable ignore rules")
        for line in doc["content"].splitlines():
            line = line.rstrip()
            if not line or line.startswith("#"):
                continue
            negate = line.startswith("!")
            line = line[1:] if negate else line
            if line.startswith(("\\#", "\\!")):
                line = line[1:]
            dirs_only = line.endswith("/")
            line = line.rstrip("/")
            if not line:
                continue
            if len(extra) + len(inherited) >= MAX_RULES or len(line) > 1024:
                raise ValueError("ignore rule limit")
            extra.append((len(parents), tuple(line.lstrip("/").split("/")), "/" in line, dirs_only, negate))
    return inherited + tuple(extra) if extra else inherited


def search_files(workspace, params):
    keys = {"query", "excludedPaths", "includeHidden", "respectGitignore"}
    if (not isinstance(params, dict) or set(params) != keys or
            not isinstance(params["query"], str) or not 0 < len(params["query"].strip()) <= 1024 or
            not isinstance(params["excludedPaths"], list) or len(params["excludedPaths"]) > 1024 or
            not all(isinstance(path, str) and len(path) <= 4096 for path in params["excludedPaths"]) or
            type(params["includeHidden"]) is not bool or type(params["respectGitignore"]) is not bool):
        raise ModelError(400, "invalid_search", "请输入文件名或相对路径，并检查搜索选项")
    needle = params["query"].strip().lower()
    by_path = "/" in needle
    exclusions = set(params["excludedPaths"])
    hidden, respect = params["includeHidden"], params["respectGitignore"]
    matches = {}
    queue = deque([((), ())])
    incomplete = False
    visited = 0
    deadline = time.monotonic() + 6
    while queue:
        parents, rules = queue.popleft()
        if time.monotonic() >= deadline:
            incomplete = True
            break
        try:
            children = workspace.readdir({"path": "/".join(parents) or ".", "includeHidden": hidden or respect})
            if respect:
                rules = _rules(workspace, children, parents, rules)
        except Exception as exc:
            # Workspace raises its own HTTP-shaped error for a large or unreadable directory.
            if not isinstance(exc, (OSError, ValueError)) and not hasattr(exc, "status"):
                raise
            incomplete = True
            continue
        for entry in children:
            name, kind = entry["name"], entry["type"]
            if (entry.get("isSymbolicLink") or kind not in ("directory", "file") or
                    name.casefold() in PRIVATE or (not hidden and name.startswith(".")) or
                    name in exclusions or name in ("", ".", "..") or "/" in name or "\\" in name):
                continue
            visited += 1
            if visited > MAX_ENTRIES or time.monotonic() >= deadline:
                queue.clear()
                incomplete = True
                break
            parts = (*parents, name)
            relative = "/".join(parts)
            if relative in exclusions or _ignored(parts, kind == "directory", rules):
                continue
            if kind == "directory":
                if len(parts) >= 64:
                    incomplete = True
                else:
                    queue.append((parts, rules))
                continue
            # As in the original rg --files implementation, directories are
            # inferred from admitted files. Empty or fully excluded trees vanish.
            for length in range(len(parts), 0, -1):
                candidate = "/".join(parts[:length]) if by_path else parts[length - 1]
                if needle in candidate.lower():
                    path = "/".join(parts[:length])
                    matches[path] = "file" if length == len(parts) else "directory"
    paths = sorted(matches, key=lambda path: (path.count("/"), path.encode("utf-16-be", "surrogatepass")))
    return {"matches": [{"path": path, "type": matches[path]} for path in paths[:MAX_RESULTS]],
            "truncated": len(paths) > MAX_RESULTS, "incomplete": incomplete}
