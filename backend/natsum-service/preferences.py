"""Workspace-scoped settings shared by the original Gloom and Dumps controls."""
from __future__ import annotations

import threading
import json
from pathlib import Path
from functools import lru_cache
from omlx import ModelError

DEFAULTS = {
    "maxParallelToolCalls": 10, "timeoutMs": 120000, "maxOutputBytes": 64000,
    "maxDepth": 1, "maxActiveSubagents": 8,
}
LIMITS = {k: (0 if k == "maxDepth" else 1, 600000 if k == "timeoutMs" else 2**53 - 1) for k in DEFAULTS}


DEFAULT_PERMISSION = "workspace-write"
PERMISSION_PRESETS = ("read-only", "workspace-write", "danger-full-access")


def default_permission(values):
    """Resolve the new-session default, including stores created before this preference."""
    selected = values.get("defaultPermission", DEFAULT_PERMISSION)
    return selected if selected in PERMISSION_PRESETS else "read-only"


CHAT_CHOICES = {
    "transcriptView": ("compact", "standard", "detailed", "verbose"),
    "collapseTiming": ("completion", "next-input"),
    "foldedReplies": ("all", "final"),
    "performanceUsage": ("compact", "detailed"),
}
TASKS = ("coding","office","arithmetic","chat", "plan", "goal", "file", "workflow")


def valid_rules(rules):
    if not isinstance(rules, list) or len(rules) > 640:
        return False
    seen = set()
    for rule in rules:
        if not isinstance(rule, dict) or set(rule) != {"provider", "model", "task", "executor"}:
            return False
        if (not isinstance(rule["provider"], str) or not 1 <= len(rule['provider']) <= 512 or '\x00' in rule['provider']
                or not isinstance(rule["model"], str) or not 1 <= len(rule["model"]) <= 512
                or rule["task"] not in TASKS or rule["executor"] not in ("model", "natsum", "pi", "zcode", "codex", "claude", "dsh", "opencode", "loop")):
            return False
        key = (rule["provider"], rule["model"], rule["task"])
        if key in seen:
            return False
        seen.add(key)
    return True


@lru_cache(maxsize=1)
def dumps_plugin_ids():
    inventory = Path(__file__).resolve().parents[2] / "frontend/dumps-host/public/inventory.json"
    try:
        return frozenset(entry["id"] for entry in json.loads(inventory.read_text())["entries"])
    except (OSError, ValueError, KeyError, TypeError):
        return frozenset()


# These Cordis leaf plugins are the same switches shown in Gloom. Trajectory
# remains a presentation choice there because Dumps' attachments depend on it.
SHARED_PLUGINS = {"plugin." + name: "@dumps/dumps-client-" + name for name in
                  ("ui-sidebar-files", "ui-sidebar-terminal", "ui-goal", "ui-plan", "ui-permission-presets")}
DISABLED = "natsumDumpsDisabledPlugins"


def shared_values(values):
    result = {key: value for key, value in values.items() if value is not None}
    disabled = set(result.get(DISABLED, ()))
    for key, plugin in SHARED_PLUGINS.items():
        if result.get(key) is False:
            disabled.add(plugin)
        if plugin in disabled:
            result[key] = False
    if disabled or DISABLED in values:
        result[DISABLED] = sorted(disabled)
    return result


class Preferences:
    def __init__(self):
        self.lock = threading.Lock()
        self.snapshot = {"revision": 0, "values": {}}

    def call(self, params, history, *, validated_gloom_fields=None):
        if params:
            patch = params.get("patch")
            clear_fields = params.get('clearFields', [])
            revision = params.get("expectedRevision")
            if (set(params) - {"patch", "expectedRevision", "clearFields"} or not {'patch','expectedRevision'} <= set(params) or not isinstance(patch, dict)
                    or type(revision) is not int or revision < 0 or len(patch) > 64):
                raise ModelError(400, "invalid_settings", "需要设置内容和当前版本")
            if (not isinstance(clear_fields, list) or len(clear_fields) > 64
                    or any(not isinstance(key, str) or not key.startswith('gloom.')
                        or key == 'gloom.nativeModelSelection' or key in patch
                        or validated_gloom_fields is None or key[6:] not in validated_gloom_fields
                        for key in clear_fields) or len(set(clear_fields)) != len(clear_fields)):
                raise ModelError(400, 'invalid_settings', '设置重置未通过原始字段验证')
            for key, value in patch.items():
                if key == "routingObjective":
                    valid = value in ("quality","speed","tokens")
                elif key == "routeRules":
                    valid = valid_rules(value)
                elif key == "natsumDumpsDisabledPlugins":
                    ids = dumps_plugin_ids()
                    valid = (isinstance(value, list) and len(value) <= len(ids)
                             and all(isinstance(v, str) and v in ids for v in value)
                             and len(set(value)) == len(value))
                elif key == "defaultPermission":
                    valid = isinstance(value, str) and value in PERMISSION_PRESETS
                elif key in CHAT_CHOICES:
                    valid = value in CHAT_CHOICES[key]
                elif key == "approvalPrompts":
                    # 兼容旧客户端存储。审批随会话权限派发，旧值不能覆盖手动审批和越界确认。
                    valid = value is None or type(value) is bool
                elif key in LIMITS:
                    low, high = LIMITS[key]
                    valid = value is None or type(value) is int and low <= value <= high
                elif key == "subagentModelSelectionEnabled":
                    valid = value is None or type(value) is bool
                elif key in ("subagentAllowedModels", "subagentDefaultModel"):
                    models = value if key == "subagentAllowedModels" else [value]
                    valid = value is None or (isinstance(models, list) and len(models) <= 128 and all(
                        isinstance(m, dict) and set(m) == {"provider", "model"} and isinstance(m['provider'], str)
                        and 1 <= len(m['provider']) <= 512 and '\x00' not in m['provider']
                        and isinstance(m["model"], str) and 1 <= len(m["model"]) <= 512 for m in models))
                elif key == "userInstructions":
                    valid = isinstance(value, str) and len(value.encode("utf-8")) <= 102400
                elif key.startswith("plugin."):
                    valid = key in {"plugin.ui-sidebar-files", "plugin.ui-goal", "plugin.ui-plan",
                                    "plugin.ui-trajectory", "plugin.ui-sidebar-terminal", "plugin.ui-permission-presets"} and type(value) is bool
                elif key == 'gloom.nativeModelSelection':
                    valid = value is None or (
                        isinstance(value, dict) and not set(value) - {'providerId', 'modelId', 'options'}
                        and all(isinstance(value.get(name), str) and 1 <= len(value[name]) <= 512
                                for name in ('providerId', 'modelId'))
                        and isinstance(value.get('options', {}), dict)
                        and len(json.dumps(value.get('options', {}), ensure_ascii=False).encode()) <= 65536)
                elif key.startswith("gloom."):
                    if validated_gloom_fields is not None:
                        valid = key[6:] in validated_gloom_fields
                        if not valid:
                            raise ModelError(400, 'invalid_settings', '设置未通过原始字段验证')
                        continue
                    # Only presentation preferences may flow through the UI's original settingService.
                    valid = key[6:] in {
                        "locale", "theme", "interfaceMode", "terminalFontFamily", "terminalInheritSystemProfile",
                        "messageStreamShowReasoning", "messageStreamShowTodos", "gloomInteractionBehavior",
                        "toolSearchMode", "nativeSearchEnhancementsEnabled", "totalTokensReminderEnabled",
                        "askUserQuestionAutoResolutionEnabled", "agentAlwaysBackgroundEnabled", "keepAwakeWhileRunning",
                        "fontSize", "fontFamily", "codeFontFamily", "codeFontSize", "fontSmoothing",
                        "taskAutoArchiveEnabled", "taskAutoArchiveOlderThanDays", "modelIoFullRetentionEnabled",
                        "receivePreviewUpdates", "autoDownloadAndInstallUpdates",
                        "settingsSyncFirstRunPromptHandled",
                    } and (type(value) in (int, bool) or isinstance(value, str) and len(value) < 1024)
                else:
                    valid = False
                if not valid:
                    raise ModelError(400, "invalid_settings", "此偏好不受支持或数值越界")
        if params and (DISABLED in patch or SHARED_PLUGINS.keys() & patch.keys()):
            # Commit the two wire formats together under the same optimistic revision.
            prior = shared_values((history.call({"op": "preferences"}) if history else self.snapshot)["values"])
            disabled = set(patch.get(DISABLED, prior.get(DISABLED, ())))
            patch = dict(patch)
            for key, plugin in SHARED_PLUGINS.items():
                if key in patch:
                    if DISABLED in patch and patch[key] == (plugin in disabled):
                        raise ModelError(400, "plugin_conflict", "同一插件的开关值冲突")
                    (disabled.discard if patch[key] else disabled.add)(plugin)
                if key in prior or plugin in disabled:
                    patch[key] = plugin not in disabled
            patch[DISABLED] = sorted(disabled)
            params = {**params, "patch": patch}
        if params and any(key.startswith("subagent") for key in patch):
            prior = (history.call({"op": "preferences"}) if history else self.snapshot)["values"]
            desired = {**prior, **patch}
            routes = desired.get("subagentAllowedModels") or []
            unique = {(item["provider"], item["model"]) for item in routes}
            if len(unique) != len(routes) or (desired.get("subagentModelSelectionEnabled") and not routes):
                raise ModelError(400, "invalid_model", "启用子代理选模时需要至少一个模型，且不能重复")
            if desired.get("subagentDefaultModel") and desired["subagentDefaultModel"] not in routes:
                raise ModelError(400, "invalid_model", "默认子代理模型必须在允许列表内")
        if history:
            snapshot = history.call({"op": "preferences", **params})
        else:
            with self.lock:
                if params:
                    if revision != self.snapshot["revision"]:
                        raise ModelError(409, "REVISION_CONFLICT", "设置已在其它窗口更新，请刷新")
                    values = {**self.snapshot['values'], **patch}
                    for key in clear_fields: values.pop(key, None)
                    self.snapshot = {"revision": revision + 1, "values": values}
                snapshot = self.snapshot
        return {"revision": snapshot["revision"], "values": shared_values(snapshot["values"])}
