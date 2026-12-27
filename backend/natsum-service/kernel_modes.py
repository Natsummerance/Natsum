"""Translate the negotiated kernel configuration for routing and display."""
from preferences import PERMISSION_PRESETS


def permission_modes(caps, approvals=False):
    """Use the actual preset table. An approval override cannot add a capability."""
    declared = caps.get("permissionModes")
    if not isinstance(declared, dict):
        return {}
    override = caps.get("approvalPermissionModes") if approvals else None
    result = {}
    for key in (*PERMISSION_PRESETS, "plan"):
        binding = declared.get(key)
        if not isinstance(binding, str) or not binding.strip():
            continue
        if isinstance(override, dict) and isinstance(override.get(key), str) and override[key].strip():
            binding = override[key]
        result[key] = binding
    if (caps.get("planMode") is not True or caps.get("nativePlan") is not True
            or "read-only" not in result):
        result.pop("plan", None)
    return result


def turn_mode(active):
    """Owned run facts only, never infer a permission from the previous executor."""
    from executors import capabilities, preset_capabilities
    context = getattr(active, "runtime_context", None) or {}
    permission = context.get("permission")
    if permission not in PERMISSION_PRESETS:
        return {}
    plan = getattr(active, "live_plan", context.get("planMode")) is True
    if plan:
        permission = "read-only"
    prompts = context.get("approvalPrompts") is True
    caps = preset_capabilities(capabilities(active.executor), context.get("preset", "standard"))
    mode = permission_modes(caps, prompts).get("plan" if plan else permission)
    result = dict(permission=permission, planActive=plan, approvalPrompts=prompts)
    if mode:
        result["nativeMode"] = mode
    revision = getattr(active, "mode_revision", None)
    if type(revision) is int:
        result["modeRevision"] = revision
    return result
