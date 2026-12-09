"""Trusted worktree fork orchestration; the official kernel owns all history.

Called only by NativeServices' private original Host worktree port, while its
child admission is already held. Never reacquire the same parent/child gate.
"""
import copy
from pathlib import Path
import re

from native_actors import authority
from omlx import ModelError


def _parent_actor(services, sid, bridge):
    """Authorize a frozen ledger without nesting the existing Host lease."""
    request_id, active, _payload, _selection = services._prepare(
        {'sessionId': sid}, sid, bridge, 'zcode')
    try:
        digest = authority(bridge, active)
        actors = {id(actor): actor for actor in services._actors(sid, 'zcode')
                  if getattr(actor, 'authority', None) == digest}
        if len(actors) > 1:
            raise ModelError(409, 'native_identity_ambiguous', '父会话存在多个原生身份，没有猜测分支目标')
        if actors:
            return next(iter(actors.values()))
        profile = Path(active.runtime_context['profile']) / 'zcode/native-state' / digest
        descriptor = services.sessions[sid]
        # A different account must not initialize a fresh empty session with the
        # old host ID and present that as a fork of the original conversation.
        if not (profile / 'sessions.db').is_file() and not descriptor.get('nativeUnboundProfile'):
            raise ModelError(403, 'native_authority_mismatch', '当前账号没有父会话原生账本的执行权限')
    finally:
        bridge.finish(request_id, active)
    return services._initialize({'sessionId': sid}, sid, bridge, 'zcode', admitted=True)


def fork_worktree(services, params, *, bridge):
    """Return the original fork ACK, after registering the actual native child."""
    root = services.server.workspace.root
    envelope = services._local('nativeProtocol', 'validateCommand', [{
        'envelope': params.get('envelope'),
        'workspace': {'workspacePath': root, 'workspaceKey': root},
    }])
    if envelope['type'] != 'forkAssistant':
        raise ModelError(400, 'invalid_worktree_command', '此入口只接收原生目标行分支')
    sid = envelope.get('sessionId')
    target = envelope['payload'].get('targetCwd')
    if not isinstance(target, dict) or not sid:
        raise ModelError(400, 'invalid_worktree_command', '工作树分支缺少父会话或目标目录')
    child = target['childSessionId']
    if child == sid or re.fullmatch(r'[A-Za-z0-9_-]{1,256}', child) is None:
        raise ModelError(400, 'invalid_session', '工作树子会话标识无效')
    try:
        cwd = Path(target['cwd']).resolve(strict=True)
        recorded = Path(target['worktreeCreation']['path']).resolve(strict=True)
    except (ValueError, OSError):
        raise ModelError(400, 'invalid_worktree_cwd', '受管工作树目录不存在') from None
    if not Path(target['cwd']).is_absolute() or not cwd.is_dir() or recorded != cwd:
        raise ModelError(400, 'invalid_worktree_cwd', '受管工作树记录与目标目录不一致')
    with services.lock:
        parent = copy.deepcopy(services.sessions.get(sid))
        existing = copy.deepcopy(services.sessions.get(child))
    if not parent:
        raise ModelError(404, 'native_session_not_found', '父原生会话尚未登记')
    if parent.get('executor') != 'zcode' or params.get('executor', 'auto') not in ('auto', 'model', 'zcode'):
        raise ModelError(409, 'native_worktree_fork_adapter_incomplete', '此目标工作树分支当前接入 ZCode 原生协议；没有改用空会话')
    if existing:
        receipt = existing.get('commandReceipts', {}).get(envelope['commandId'])
        if receipt is not None:
            return {**receipt, 'status': 'duplicate'}
        raise ModelError(409, 'native_session_exists', '预分配的子会话已存在，没有覆盖其账本')
    try:
        actor = _parent_actor(services, sid, bridge)
    except ModelError as error:
        raise ModelError(error.status, error.code, '父原生身份恢复失败：' + error.message) from error
    capabilities = actor.request('runtime/capabilities', {'hostCapabilities': {'sessionWorkspaceRouting': True}})
    if capabilities.get('worktreeCwd') is not True:
        raise ModelError(409, 'native_worktree_cwd_unavailable', '当前官方运行时没有确认工作树 cwd 协议，没有忽略目标目录')
    native_parent = parent.get('nativeSessionId') or sid
    native_workspace = copy.deepcopy(envelope['workspace'])
    if parent.get('nativeWorktree'):
        native_workspace['workspacePath'] = parent['nativeWorkspacePath']
        if 'workspaceKey' in native_workspace:
            native_workspace['workspaceKey'] = parent['nativeWorkspacePath']
    # Same explicit activation used by the original Host before row commands.
    # A readable ledger/actor ACK does not imply the session runtime is ready.
    try:
        actor.request('natsum/host/rpc', {'method': 'session/lifecycle/ensureReady', 'params': {
            'sessionId': native_parent, 'workspace': native_workspace,
        }})
        readiness = actor.request('natsum/host/rpc', {'method': 'session/lifecycle/getState', 'params': {
            'sessionId': native_parent,
        }})
    except ModelError as error:
        raise ModelError(error.status, error.code, '父原生运行时就绪失败：' + error.message) from error
    if readiness.get('sessionId') != native_parent or readiness.get('state') != 'ready':
        raise ModelError(409, 'native_fork_parent_not_ready', '父原生运行时没有确认目标账本就绪，未提交分支命令')
    wire = {**copy.deepcopy(envelope), 'sessionId': native_parent, 'workspace': native_workspace}
    try:
        ack = actor.request('natsum/host/rpc', {'method': 'v4/command', 'params': wire})
    except ModelError as error:
        raise ModelError(error.status, error.code, '官方工作树分支命令失败：' + error.message) from error
    # Failed/stale/rejected ACKs are the original command decision, not a
    # successful empty-session fallback. Native CAS/row semantics stay intact.
    if not isinstance(ack, dict) or ack.get('status') not in ('accepted', 'duplicate'):
        return ack
    born = ack.get('result', {})
    if born.get('type') != 'forkAssistant' or born.get('sessionId') != child:
        raise ModelError(502, 'native_fork_identity_mismatch', '官方分支没有返回预分配的子会话标识，未伪造登记')
    # The original child activation may reverse-query Host project lineage.
    # First register its real persisted header, not a synthetic ready snapshot.
    listed = actor.request('natsum/host/rpc', {'method': 'session/list', 'params': {
        'sessionIds': [child],
    }})
    header = next((row for row in listed.get('sessions', []) if row.get('sessionId') == child), {})
    try:
        actual_cwd = Path(header.get('cwd') or header['workspace']['workspacePath']).resolve(strict=True)
        actual_root = Path(header['workspace']['workspacePath']).resolve(strict=True)
    except (KeyError, TypeError, ValueError, OSError):
        raise ModelError(502, 'native_fork_snapshot_invalid', '官方分支快照没有完整工作区身份，原账本保留') from None
    # The pinned native fork may initially use its execution directory as its
    # workspace. Keep that real native identity separate from the trusted Host
    # project root; never invent a root in an SDK snapshot.
    if header.get('sessionId') != child or actual_cwd != cwd or actual_root not in (Path(root), cwd):
        raise ModelError(502, 'native_worktree_cwd_mismatch', '官方分支的真实 cwd 或 workspace 不符，原账本保留')
    with services.lock:
        if child in services.sessions:
            raise ModelError(409, 'native_session_exists', '子会话登记已变化，原生分支账本保留')
        inherited = {key: copy.deepcopy(parent[key]) for key in (
            'selection', 'models', 'limits', 'thoughtLevels', 'mode', 'persistence') if key in parent}
        services.sessions[child] = {
            **inherited, 'executor': 'zcode', 'nativeSessionId': child,
            'nativeProfileOwner': parent.get('nativeProfileOwner') or sid,
            'parentSessionId': sid, 'workspacePath': root, 'cwd': str(cwd),
            'nativeWorkspacePath': str(actual_root), 'nativeWorktree': True,
            'createdAt': header['createdAt'], 'closed': False, 'nativeAgentFacade': True,
            'commandReceipts': {envelope['commandId']: copy.deepcopy(ack)},
        }
        services._write_descriptor(child)
        services.sessions[sid].setdefault('commandReceipts', {})[envelope['commandId']] = copy.deepcopy(ack)
        services._write_descriptor(sid)
    pool = services.server.native_actors
    with pool.lock:
        aliases = [(key, producer) for key, producer in pool.actors.items()
                   if producer is actor and key[0] == root and key[2] == 'zcode']
        for key, producer in aliases:
            pool.actors[(key[0], child, key[2], key[3])] = producer
    # Registration precedes activation because the original reverse Host port
    # resolves the new task's actual reserved worktree directory here.
    try:
        snapshot = actor.request('natsum/host/rpc', {'method': 'session/resume', 'params': {
            'sessionId': child, 'workspace': {'workspacePath': str(actual_root), 'workspaceKey': str(actual_root)},
        }})
    except ModelError as error:
        raise ModelError(error.status, error.code, '已登记原生子会话恢复失败：' + error.message) from error
    resumed_header = snapshot['session']
    # The pinned strict session header has no cwd field. Its workspace may be
    # projected to the requested Host scope, so it is not an execution-cwd fact.
    if resumed_header['sessionId'] != child or ('cwd' in resumed_header and Path(resumed_header['cwd']).resolve(strict=True) != cwd):
        raise ModelError(502, 'native_worktree_cwd_mismatch', '恢复后的官方子会话没有保留真实工作树 cwd')
    with actor.lock:
        actor.native_snapshots[child] = copy.deepcopy(snapshot)
    # Preserve the original V4 rows/IDs for the main history view before the
    # first prompt. This read-only control does not switch the current session.
    actor.request('natsum/host/cache-ledger', {'sessionId': child})
    services._changed(child, 'state')
    return ack
