"""Record already-checked-out source snapshots. Never fetches or executes upstream code."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPOS = {
    "zcode": ("https://github.com/zai-org/ZCode.git", "Apache-2.0"),
    "dsh": ("https://github.com/deepseek-ai/deepseek-harness.git", "MIT"),
    "codex": ("https://github.com/openai/codex.git", "Apache-2.0"),
    "opencode": ("https://github.com/anomalyco/opencode.git", "MIT"),
    "pi": ("https://github.com/earendil-works/pi.git", "MIT"),
    "loop": ("https://github.com/soketlabs/loop.git", "Apache-2.0"),
    "claude-acp": ("https://github.com/agentclientprotocol/claude-agent-acp.git", "Apache-2.0"),
    "claude-sdk": ("https://github.com/anthropics/claude-agent-sdk-typescript.git", "Anthropic terms; inspect LICENSE.md"),
}
# Official GitHub branch refs queried on 2026-12-08; this script does not refresh them.
OFFICIAL_REFS = {
    "zcode": "82a618d43999f50b22115cfba5d602ec2c6b9e8b",
    "dsh": "da0d9842537f4ce472691d53ad9467eaa5a0b0a8",
    "codex": "04710249572b1a54fd7a1cf568d53cc34e9c13a3",
    "opencode": "4802b22ce288f42afde033af251ca59f992189f1",
    "pi": "e6282244219b72d79cc7ece74463a68d982d868c",
    "loop": "9eb790bdab337c2420172280378364fdb35ded5c",
    "claude-acp": "92b3392c385acf9218786b810e33a8e69933c474",
    "claude-sdk": "9ca737554f4be58a54fc2f8cf55dd57d5c10a273",
}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def main() -> None:
    sources = []
    for name, (expected_origin, license_name) in REPOS.items():
        repo = ROOT / "upstream" / name
        origin = git(repo, "config", "--get", "remote.origin.url")
        if origin != expected_origin:
            raise RuntimeError(f"unexpected source for {name}")
        status = git(repo, "status", "--porcelain=v1", "--untracked-files=no")
        if status:
            raise RuntimeError(f"tracked source in {name} is not clean or checkout is incomplete")
        files = git(repo, "ls-files", "-t").splitlines()
        commit = git(repo, "rev-parse", "HEAD")
        sparse = git(repo, "config", "--bool", "core.sparsecheckout") == "true"
        sources.append({
            "id": name,
            "origin": origin,
            "commit": commit,
            "official_ref_checked_on": "2026-12-08",
            "official_ref_at_check": OFFICIAL_REFS[name],
            "matches_official_ref_at_check": commit == OFFICIAL_REFS[name],
            "download_route": "gh-proxy.com mirror, compared with official ref" if name in {"zcode", "opencode"} else "official GitHub",
            "origin_default_branch_at_clone": git(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD"),
            "commit_time": git(repo, "show", "-s", "--format=%cI", "HEAD"),
            "license": license_name,
            "checkout": "sparse" if sparse else "full",
            "sparse_paths": git(repo, "sparse-checkout", "list").splitlines() if sparse else [],
            "checked_out_files": sum(line.startswith("H ") for line in files),
            "tracked_files_clean": True,
        })
    result = {"created_utc": datetime.now(timezone.utc).isoformat(), "scope": "source snapshots only; independent installed versions are in docs/runtime-lock.json", "sources": sources}
    target = ROOT / "docs" / "upstream-lock.json"
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Recorded {len(sources)} clean source snapshots in {target.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
