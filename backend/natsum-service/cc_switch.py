"""cc-switch 式供应商切换：Natsum 内置 CLI 内核（Claude Code / Codex）。

行为等价于开源项目 farion1231/cc-switch（MIT，https://github.com/farion1231/cc-switch）：
为每个内置内核维护一个持久化的供应商目标，切换结果写入 data_root 下的 JSON，
并按 cc-switch 的惯例物化内核自己的 profile 配置——Claude 写 CLAUDE_CONFIG_DIR
的 settings.json env（ANTHROPIC_BASE_URL / ANTHROPIC_AUTH_TOKEN / ANTHROPIC_API_KEY），
Codex 写 CODEX_HOME 的 config.toml（model_provider / model_providers.natsum）。

runners（backend/natsum-claude/run.mjs、backend/natsum-codex/run.mjs）在每次启动时
通过 backend/native-cc-switch.mjs 读取同一份状态文件并重新物化 profile，因此运行中的
选择永远覆盖过期的配置文件；没有选择时默认 deeksuck-omlx（前端接入的本机中转）。
"""
from __future__ import annotations

import hashlib
import json
import os
import host_fs as fs
import re
import tempfile
import threading
from pathlib import Path
from urllib.parse import urlsplit

from omlx import ModelError

KERNELS = {"claude": "Claude Code", "codex": "Codex"}
DEFAULT_PROVIDER = "deeksuck-omlx"
OFFICIAL_PROVIDER = "official"
STATE_NAME = "cc-switch.json"
LOCK = threading.Lock()
_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
_CLAUDE_ENV_KEYS = ("ANTHROPIC_BASE_URL", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_API_KEY")
_NATSUM_SECTION = "[model_providers.natsum]"


def state_file(data_root) -> Path:
    return Path(data_root) / STATE_NAME


def _empty() -> dict:
    return {"version": 1,
            "selections": {kernel: DEFAULT_PROVIDER for kernel in KERNELS},
            "custom": {kernel: [] for kernel in KERNELS}}


def _normalize_base(value: object) -> str:
    """Canonical stored base: scheme://host[:port][/prefix], no trailing slash, no /v1.

    Runners derive protocol paths from it: the Claude CLI appends /v1/messages to
    ANTHROPIC_BASE_URL, Codex receives base + /v1 and appends /responses.
    """
    if not isinstance(value, str) or not value or len(value) > 4096 or any(ord(c) < 32 for c in value):
        raise ModelError(400, "invalid_provider", "供应商地址无效")
    parsed = urlsplit(value)
    if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username or parsed.password \
            or parsed.query or parsed.fragment:
        raise ModelError(400, "invalid_provider", "供应商地址须为不含凭据的 HTTP(S) 地址")
    local = parsed.hostname in ("localhost", "127.0.0.1", "::1")
    if parsed.scheme == "http" and not local:
        raise ModelError(400, "invalid_provider", "远程供应商须使用 HTTPS")
    try:
        port = parsed.port
    except ValueError as error:
        raise ModelError(400, "invalid_provider", "供应商端口无效") from error
    if port is not None and not 1 <= port <= 65535:
        raise ModelError(400, "invalid_provider", "供应商端口无效")
    path = parsed.path.rstrip("/")
    if path.endswith("/v1"):
        path = path[:-3]
    return f"{parsed.scheme}://{parsed.netloc}{path}"


def _custom_entry(entry: object) -> dict:
    if not isinstance(entry, dict) or set(entry) - {"id", "name", "baseUrl", "apiKey"}:
        raise ModelError(400, "invalid_provider", "自定义供应商字段无效")
    provider_id = entry.get("id")
    if not isinstance(provider_id, str) or _ID.fullmatch(provider_id) is None:
        raise ModelError(400, "invalid_provider", "自定义供应商 id 须为小写字母、数字、下划线或连字符")
    name = entry.get("name")
    if not isinstance(name, str) or not name.strip() or len(name) > 80 or any(ord(c) < 32 for c in name):
        raise ModelError(400, "invalid_provider", "自定义供应商名称无效")
    api_key = entry.get("apiKey", "")
    if not isinstance(api_key, str) or len(api_key) > 4096 or any(ord(c) < 32 for c in api_key):
        raise ModelError(400, "invalid_provider", "自定义供应商密钥无效")
    return {"id": provider_id, "name": name.strip(),
            "baseUrl": _normalize_base(entry.get("baseUrl")), "apiKey": api_key}


def _read(data_root) -> dict:
    path = state_file(data_root)
    try:
        raw = json.loads(path.read_text())
    except FileNotFoundError:
        return _empty()
    except (OSError, ValueError) as error:
        raise ModelError(503, "invalid_cc_switch_state", "供应商切换状态无法读取") from error
    if not isinstance(raw, dict) or raw.get("version") != 1:
        raise ModelError(503, "invalid_cc_switch_state", "供应商切换状态版本无效")
    state = _empty()
    selections, custom = raw.get("selections"), raw.get("custom")
    if isinstance(custom, dict):
        for kernel in KERNELS:
            rows = custom.get(kernel)
            if isinstance(rows, list):
                state["custom"][kernel] = [row for row in rows if isinstance(row, dict)
                                           and isinstance(row.get("id"), str) and _ID.fullmatch(row["id"])
                                           and isinstance(row.get("name"), str)
                                           and isinstance(row.get("baseUrl"), str)]
    if isinstance(selections, dict):
        for kernel in KERNELS:
            value = selections.get(kernel)
            known = {DEFAULT_PROVIDER, OFFICIAL_PROVIDER} | {row["id"] for row in state["custom"][kernel]}
            if isinstance(value, str) and value in known:
                state["selections"][kernel] = value
    return state


def _write(data_root, state: dict) -> None:
    path = state_file(data_root)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as temp:
        fs.fchmod(temp.fileno(), 0o600)
        json.dump(state, temp, ensure_ascii=False, indent=2)
        temp.write("\n")
        name = temp.name
    os.replace(name, path)


def _providers(kernel: str, state: dict) -> list[dict]:
    official = "Anthropic 官方（CLI 登录 / ANTHROPIC_API_KEY）" if kernel == "claude" \
        else "OpenAI 官方（ChatGPT 登录 / OPENAI_API_KEY）"
    rows = [{"id": DEFAULT_PROVIDER, "name": "DeekSuck · oMLX 本机中转", "kind": "builtin-relay"},
            {"id": OFFICIAL_PROVIDER, "name": official, "kind": "builtin-official"}]
    for entry in state["custom"][kernel]:
        rows.append({"id": entry["id"], "name": entry["name"], "kind": "custom", "baseUrl": entry["baseUrl"]})
    return rows


def _view(state: dict, relay_base_url: str = "") -> dict:
    return {"kernels": [{"id": kernel, "name": name, "providers": _providers(kernel, state),
                         "selected": state["selections"][kernel], "defaultProvider": DEFAULT_PROVIDER}
                        for kernel, name in KERNELS.items()],
            "relayBaseUrl": relay_base_url if isinstance(relay_base_url, str) else ""}


def list_state(data_root, *, relay_base_url: str = "") -> dict:
    with LOCK:
        return _view(_read(data_root), relay_base_url)


def resolve_target(data_root, kernel) -> dict:
    """The runner-facing resolution: {'mode': 'relay'|'official'|'custom', 'baseUrl', 'apiKey'}."""
    if not isinstance(kernel, str) or kernel not in KERNELS:
        raise ModelError(400, "invalid_kernel", "内核仅支持 claude 与 codex")
    with LOCK:
        state = _read(data_root)
    return _target(kernel, state)


def route_snapshot(data_root, kernel) -> tuple[str, str]:
    """The process identity and the runner must agree on the same provider."""
    target = resolve_target(data_root, kernel)
    route = [target["mode"], target["baseUrl"], target["apiKey"]]
    raw = json.dumps(route, separators=(",", ":"), ensure_ascii=False).encode()
    return target["mode"], hashlib.sha256(raw).hexdigest()


def _target(kernel: str, state: dict) -> dict:
    provider = state["selections"][kernel]
    if provider == OFFICIAL_PROVIDER:
        return {"mode": "official", "baseUrl": "", "apiKey": ""}
    if provider == DEFAULT_PROVIDER:
        return {"mode": "relay", "baseUrl": "", "apiKey": ""}
    entry = next((row for row in state["custom"][kernel] if row["id"] == provider), None)
    if entry is None:
        return {"mode": "relay", "baseUrl": "", "apiKey": ""}
    return {"mode": "custom", "baseUrl": entry["baseUrl"], "apiKey": entry.get("apiKey", "")}


def _resolved_base(target: dict, relay: dict | None) -> str:
    if target["mode"] == "official":
        return ""
    if target["mode"] == "custom":
        return target["baseUrl"]
    base = relay.get("baseUrl") if isinstance(relay, dict) else None
    return base if isinstance(base, str) else ""


def _profile_dirs(data_root, kernel: str) -> list[Path]:
    """Kernel profile directories: direct scratch and actor native-state stores."""
    base = Path(data_root) / "native-sessions"
    try:
        found = []
        for path in sorted(base.glob(f"*/*/{kernel}")):
            if not path.is_dir():
                continue
            found.append(path)
            found.extend(child for child in sorted((path / "native-state").glob("*")) if child.is_dir())
        return found
    except OSError:
        return []


def _materialize_claude(profile: Path, target: dict, relay: dict | None) -> None:
    base = _resolved_base(target, relay)
    if target["mode"] == "relay" and not base:
        return  # 中转地址逐次运行分配；runner 启动时会带真实值重新物化。
    path = profile / "settings.json"
    settings = {}
    try:
        loaded = json.loads(path.read_text())
        if isinstance(loaded, dict):
            settings = loaded
    except (OSError, ValueError):
        settings = {}
    env = settings.get("env")
    env = dict(env) if isinstance(env, dict) else {}
    for key in _CLAUDE_ENV_KEYS:
        env.pop(key, None)
    if target["mode"] != "official":
        env["ANTHROPIC_BASE_URL"] = base
        key = target["apiKey"] if target["mode"] == "custom" else (relay or {}).get("apiKey", "")
        if isinstance(key, str) and key:
            env["ANTHROPIC_AUTH_TOKEN"] = key
            env["ANTHROPIC_API_KEY"] = key
    settings["env"] = env
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as temp:
        json.dump(settings, temp, ensure_ascii=False, indent=2)
        temp.write("\n")
        name = temp.name
    os.replace(name, path)


def _materialize_codex(profile: Path, target: dict, relay: dict | None) -> None:
    base = _resolved_base(target, relay)
    if target["mode"] == "relay" and not base:
        return
    path = profile / "config.toml"
    try:
        lines = path.read_text().splitlines() if path.exists() else []
    except OSError:
        lines = []
    kept, skipping = [], False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("["):
            skipping = stripped == _NATSUM_SECTION
            if not skipping:
                kept.append(line)
            continue
        if skipping:
            continue
        if re.match(r"model_provider\s*=", stripped):
            continue
        kept.append(line)
    if target["mode"] != "official":
        url = base if base.endswith("/v1") else base + "/v1"
        kept.insert(0, 'model_provider = "natsum"')
        kept.extend(["", _NATSUM_SECTION, 'name = "Natsum"', "base_url = " + json.dumps(url),
                     *([] if target["mode"] == "custom" and not target["apiKey"] else ['env_key = "NATSUM_OPENAI_API_KEY"']),
                     'wire_api = "responses"',
                     "supports_websockets = false", "request_max_retries = 0",
                     "stream_max_retries = 0", ""])
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    text = "\n".join(kept)
    path.write_text(text + "\n" if text else "")


def _materialize(data_root, kernel: str, target: dict, relay: dict | None) -> None:
    for profile in _profile_dirs(data_root, kernel):
        if kernel == "claude":
            _materialize_claude(profile, target, relay)
        else:
            _materialize_codex(profile, target, relay)


def _require_kernel(kernel: object) -> str:
    if not isinstance(kernel, str) or kernel not in KERNELS:
        raise ModelError(400, "invalid_kernel", "内核仅支持 claude 与 codex")
    return kernel


def switch_state(data_root, kernel, provider, *, relay: dict | None = None) -> dict:
    kernel = _require_kernel(kernel)
    if not isinstance(provider, str) or not provider:
        raise ModelError(400, "invalid_provider", "供应商标识无效")
    with LOCK:
        state = _read(data_root)
        if provider not in {row["id"] for row in _providers(kernel, state)}:
            raise ModelError(404, "unknown_provider", "供应商不存在：" + provider)
        state["selections"][kernel] = provider
        _write(data_root, state)
        target = _target(kernel, state)
    _materialize(data_root, kernel, target, relay)
    return _view(state)


def add_custom(data_root, kernel, entry) -> dict:
    kernel = _require_kernel(kernel)
    item = _custom_entry(entry)
    with LOCK:
        state = _read(data_root)
        rows = state["custom"][kernel]
        if any(row["id"] == item["id"] for row in rows):
            raise ModelError(409, "duplicate_provider", "该内核下自定义供应商已存在")
        if len(rows) >= 16:
            raise ModelError(409, "provider_limit", "每个内核最多 16 个自定义供应商")
        rows.append(item)
        _write(data_root, state)
    return _view(state)


def remove_custom(data_root, kernel, provider) -> dict:
    kernel = _require_kernel(kernel)
    with LOCK:
        state = _read(data_root)
        rows = [row for row in state["custom"][kernel] if row["id"] != provider]
        if len(rows) == len(state["custom"][kernel]):
            raise ModelError(404, "unknown_provider", "自定义供应商不存在：" + str(provider))
        state["custom"][kernel] = rows
        target = _target(kernel, state)
        if state["selections"][kernel] == provider:
            state["selections"][kernel] = DEFAULT_PROVIDER
            target = _target(kernel, state)
        _write(data_root, state)
    _materialize(data_root, kernel, target, None)
    return _view(state)


def relay_context(deeksuck=None, omlx=None) -> dict | None:
    """Best-effort stable relay endpoint for switch-time materialisation.

    The live per-run relay (NATSUM_OPENAI_BASE_URL) is owned by the runner and
    re-materialised at startup; this only seeds existing profile files.
    """
    for bridge, method in ((deeksuck, "target"), (omlx, "endpoint")):
        if bridge is None:
            continue
        try:
            target = getattr(bridge, method)()
            url = str(target.get("url", "")).rstrip("/")
        except (AttributeError, OSError, ValueError, ModelError):
            continue
        if url:
            return {"baseUrl": url[:-3] if url.endswith("/v1") else url, "apiKey": ""}
    return None
