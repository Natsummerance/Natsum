"""Recheck the process that will execute a new native turn before binding it."""
from modes import TOOL_MODES, limit_permission
from omlx import ModelError


def _check_launch(launch, permission, executor, policy):
    ceiling = policy.get('permission')
    if (ceiling not in TOOL_MODES or limit_permission(permission, ceiling) != permission
            or bool(launch.get('planMode')) != bool(policy.get('planMode'))
            or launch.get('teamEnabled') and not policy.get('teamEnabled')
            or executor == 'dsh' and launch.get('preset', 'standard') != policy.get('preset', 'standard')
            or launch.get('manualApproval') and not policy.get('manualApproval')):
        # Relabelling a running process cannot change its tool registry,
        # native plan state or OS write grant.
        raise ModelError(409, 'stale_mode', '原生进程的模式或权限已过期，请按当前设置继续任务')


def prepare_adoption(service, actor, sid, bridge, executor, selection, request_id, cwd, *, child_task=False):
    # A queued goal's first Run consumes its queue receipt. Every later turn
    # still executes in the original process, including its tool restrictions.
    launch = actor.resources.context
    permission = launch.get('permission')
    if permission not in TOOL_MODES or not launch.get('sessionId'):
        raise ModelError(409, 'native_context_unavailable', '无法确认原生进程的启动权限')
    if launch.get('planMode'):
        permission = 'read-only'
    _, active, payload, _ = service._prepare({'selection': selection, 'mode': permission},
        sid, bridge, executor, request_id=request_id, operation='adopt', cwd=cwd)
    try:
        runtime = active.runtime_context
        # _prepare binds the default on first admission, but an untouched
        # native child has no independently chosen mode. Forks do.
        if launch['sessionId'] == sid or not child_task or active.mode_revision != 0:
            _check_launch(launch, permission, executor, runtime)
        if launch['sessionId'] != sid:
            # Storage owners are not permission owners. A child still runs in
            # the producing actor, whose own session may have been restricted.
            server = service.server
            preferences = server.preferences.call({}, server.history)['values']
            parent = server.modes.change({'op': 'get', 'sessionId': launch['sessionId']}, preferences)
            _check_launch(launch, permission, executor, {
                'permission': parent['permissions']['effectiveValue'], 'planMode': parent['plan']['active'],
                'teamEnabled': parent['teamEnabled'], 'preset': parent['preset'],
                'manualApproval': parent['permissions']['effectiveValue'] == 'read-only' and not parent['plan']['active']
                    and preferences.get('plugin.ui-permission-presets') is not False})
        runtime.update(permission=permission, planMode=bool(launch.get('planMode')),
                       approvalPrompts=bool(launch.get('approvalPrompts')),
                       manualApproval=bool(launch.get('manualApproval')),
                       teamEnabled=bool(launch.get('teamEnabled')), preset=launch.get('preset', 'standard'))
        return active, payload
    except Exception:
        bridge.finish(request_id, active)
        raise
