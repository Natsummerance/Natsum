"""Read Pi's current client metadata without exporting credentials or sessions."""
import fnmatch
import json
import os
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


def _read(path):
    try:
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _base(value, *, remote=False):
    if not isinstance(value, str): return None
    try:
        parsed = urlsplit(value)
        if (parsed.username or parsed.password or parsed.query or parsed.fragment or
            parsed.scheme not in ("http", "https") or not parsed.hostname): return None
        if not remote and parsed.hostname not in ("localhost", "127.0.0.1", "::1"): return None
        if remote and parsed.hostname not in ("localhost", "127.0.0.1", "::1") and parsed.scheme != "https": return None
        path = parsed.path.rstrip("/")
        if path.endswith("/v1"): path = path[:-3]
        return urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))
    except ValueError: return None


def safe_client_config():
    directory = Path(os.environ.get("NATSUM_PI_AGENT_DIR") or Path.home() / ".pi/agent")
    registry, settings = _read(directory / "models.json"), _read(directory / "settings.json")
    enabled = settings.get("enabledModels")
    enabled = [item for item in enabled if isinstance(item, str)] if isinstance(enabled, list) else None
    models = []
    defaults = {}
    providers = registry.get("providers", {})
    for provider, source in (providers.items() if isinstance(providers, dict) else []):
        if not isinstance(source, dict): continue
        if provider in ("local-omlx", "local-qwen-q8") and _base(source.get("baseUrl")):
            defaults.setdefault("omlxBaseUrl", _base(source["baseUrl"]))
        if provider.casefold() == "deeksuck" and _base(source.get("baseUrl"), remote=True):
            defaults["deeksuckBaseUrl"] = _base(source["baseUrl"], remote=True)
        base = _base(source.get("baseUrl"))
        if not provider.startswith("local-") or base is None: continue
        for model in source.get("models", []):
            if not isinstance(model, dict) or not isinstance(model.get("id"), str): continue
            if enabled is not None and not any(fnmatch.fnmatchcase(provider + "/" + model["id"], pattern) for pattern in enabled): continue
            row = {"id": model["id"], "provider": provider, "baseUrl": base}
            if isinstance(model.get("name"), str): row["name"] = model["name"]
            for key in ("contextWindow", "maxTokens"):
                if type(model.get(key)) is int and model[key] > 0: row[key] = model[key]
            models.append(row)
    return {"models": models, "defaults": defaults,
            "defaultThinkingLevel": settings.get("defaultThinkingLevel"),
            "defaultProvider": settings.get("defaultProvider"), "defaultModel": settings.get("defaultModel")}


def compactor_config_path():
    """Resolve only Pi extension path metadata, never chats or auth settings."""
    directory = Path(os.environ.get("NATSUM_PI_AGENT_DIR") or Path.home() / ".pi/agent")
    extensions = _read(directory / "settings.json").get("extensions", [])
    if not isinstance(extensions, list): return None
    for item in extensions:
        if not isinstance(item, str): continue
        extension = Path(item).expanduser()
        if not extension.is_absolute() or extension.stem != "quality-compaction": continue
        try:
            candidate = extension.resolve(strict=True).parent.parent / "context-compaction/service.json"
            if candidate.is_file(): return candidate
        except OSError: continue
    return None


def apply_client_policy(models):
    config = safe_client_config()
    for model in models:
        if model.get("provider") == "DeekSuck": continue
        match = next((row for row in config["models"] if row["id"] == model.get("id") and row["baseUrl"] == _base(model.get("baseUrl"))), None)
        if match is None: continue
        if "name" in match: model["name"] = match["name"]
        physical = model.get("backendContextWindow", model.get("contextWindow"))
        physical = physical if type(physical) is int and physical > 0 else None
        if physical is not None: model.setdefault("backendContextWindow", physical)
        if "contextWindow" in match:
            model["contextWindow"] = min(match["contextWindow"], physical) if physical is not None else match["contextWindow"]
        if "maxTokens" in match:
            default = model.get("maxOutputTokens")
            if type(default) is int and default > 0: model.setdefault("backendDefaultOutputTokens", default)
            # oMLX settings.max_tokens is its generation default, not a hard
            # output limit. Pi already sends a request-scoped larger budget.
            limits = [match["maxTokens"]]
            if physical is not None: limits.append(physical)
            hard = model.get("hardMaxOutputTokens")
            if type(hard) is int and hard > 0: limits.append(hard)
            model["maxOutputTokens"] = min(limits)
        effort = config.get("defaultThinkingLevel")
        effort = "xhigh" if effort == "max" else effort
        if effort in model.get("efforts", []): model["defaultEffort"] = effort
        model["clientPolicy"] = "Pi"
    return models
