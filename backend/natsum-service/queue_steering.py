"""Deliver guide input once to the exact owner of a live foreground turn."""
import time
from omlx import ModelError


STEER_KERNELS = frozenset({'codex','zcode','pi','dsh','opencode'})


def _owned_actor(server, active, request_id):
    pool = getattr(server, 'native_actors', None)
    if pool is None:
        return None
    with pool.lock:
        candidates = tuple(pool.actors.values())
    matches = []
    for actor in candidates:
        with actor.lock:
            request = actor.requests.get(request_id)
            if (request and request['active'] is active and not request['settled']
                    and not actor.dead.is_set() and not actor.closing.is_set()):
                matches.append(actor)
    return matches[0] if len(matches) == 1 else None


def _reserve(owner, sid, input_id, request_id):
    """A disconnect during RPC is indeterminate. Do not automatically resend it."""
    before = owner._queue_sessions
    settings = before.get(sid, {})
    guides = {**settings.get('guidedInputIds', {}), input_id:request_id}
    owner._queue_sessions = {**before, sid:{**settings, 'guidedInputIds':guides}}
    try:
        owner._renumber(sid)
    except Exception:
        owner._queue_sessions = before
        raise


def guide(owner, sid, item, principal, remote_client):
    """Return (ack, reason). Only a known non-delivery can fall back to queue."""
    with owner.lock:
        if sid in owner.paused or sid in owner._dispatching:
            return None, 'queue_held'
        row = next((r for r in owner.rows.values() if not r['done'] and r['sessionId'] == sid), None)
        if row is None:
            return None, 'turn_idle'
        active, turn = row['active'], row['turn']
        request_id, input_id = turn['id'], item['requestId']
        if active is None or active.executor not in STEER_KERNELS or active.cancelled.is_set():
            return None, 'guide_unavailable'
        if (item.get('task','chat')!='chat' or item.get('selectedFile') or item.get('textAttachments')
                or item.get('workflowStep') or turn.get('workflowStep') or item.get('sharedContextRefs')
                or item.get('source') or item.get('conversationQuotes') or item.get('toolDisallowlist') or item.get('backgroundDispatch')
                or (turn.get('compaction') or {}).get('status')=='running'
                or str(turn.get('text','')).strip().split(maxsplit=1)[:1]==['/compact']
                or item['text'].lstrip().startswith('/')):
            return None, 'guide_requires_plain_text'
        from modes import MODE_PERMISSIONS, limit_permission
        current = getattr(active,'runtime_context',{}) or {}
        permission = turn.get('permission', current.get('permission'))
        plan = turn.get('planActive',bool(current.get('planMode')))
        mode = item.get('mode')
        if (('planEnabled' in item and item['planEnabled']!=plan)
                or item.get('mode')=='plan' and not plan
                or limit_permission(permission,item.get('permissionCeiling')) != permission
                or limit_permission(permission, mode) != permission
                or MODE_PERMISSIONS.get(mode)=='danger-full-access' and permission!='danger-full-access'):
            return None,'guide_selection_changed'
        if (item.get('executor') not in (None,'auto','model',active.executor)
                or item.get('provider') not in (None,turn.get('provider'))
                or item['model'] != turn.get('model') or item.get('effort') not in (None,turn.get('effort'))):
            return None, 'guide_selection_changed'
        if turn.get('provider') == 'DeekSuck':
            from native_browser import principal as account_identity
            identity = account_identity(getattr(active,'catalog_bridge',None))
            if not principal or identity != (principal['origin'], str(principal['userId'])):
                raise ModelError(403, 'queue_owner_mismatch', '请使用正在运行的 DeekSuck 账号继续')
    actor = _owned_actor(owner.server, active, request_id)
    if actor is None:
        return None, 'guide_not_resident'
    with owner.lock:
        if row['done'] or owner.closed or row['active'] is not active or active.cancelled.is_set():
            return None, 'turn_idle'
        owner._check_queue_request(input_id)
        after_tools=len(row['turn'].get('tools') or [])
        _reserve(owner, sid, input_id, request_id)
    result = actor.request('natsum/steer', {'requestId':request_id, 'inputId':input_id, 'text':item['text']})
    if isinstance(result,dict) and result.get('accepted') is False:
        with owner.lock:
            owner._queue_sessions[sid]['guidedInputIds'].pop(input_id, None)
        return None, result.get('reasonCode') or 'guide_unavailable'
    if not isinstance(result,dict) or result.get('accepted') is not True:
        raise ModelError(409, 'guide_unconfirmed', '内核没有确认引导，请核对当前任务，未自动重发')
    receipt = {'inputId':input_id, 'turnId':str(result.get('turnId') or request_id),'requestId':request_id,
               'afterToolCount':after_tools,'text':item['text'],
               'delivery':result.get('delivery') or 'guide', 'timestamp':int(time.time()*1000),
               'inputOrigin':'mobile' if remote_client else 'desktop'}
    if receipt['delivery']=='guide':
        owner.publish_background(request_id, {'kind':'steer', **receipt})
    return receipt, None
