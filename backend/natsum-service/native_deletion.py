"""Project confirmed native deletions into owned Host metadata only.

The original V4 storage owner deletes native ledgers and accounts for retained
artifacts. This hook never edits a CLI database or removes a native profile.
"""
import copy
from contextlib import nullcontext
from uuid import uuid4

from native_storage import NativeStorage
from omlx import ModelError


def complete_deletion(services, actor, gui_sid, result):
    """Consume the raw official V4 ACK, before any native-to-GUI projection."""
    if not isinstance(result, dict) or result.get('status') != 'deleted':
        return result
    server = services.server
    workspace = server.workspace.root
    with services.lock:
        target = services.sessions.get(gui_sid, {})
        native_sid = target.get('nativeSessionId') or gui_sid
        if target.get('executor') != 'zcode' or result.get('sessionId') != native_sid:
            raise ModelError(409, 'native_deletion_identity_mismatch', '官方删除回执与原生会话归属不一致')
        deleted = result.get('sessionIds')
        if not isinstance(deleted, list) or any(not isinstance(sid, str) for sid in deleted):
            raise ModelError(502, 'native_deletion_receipt_invalid', '官方删除回执缺少真实会话标识')
        profile_owner = target.get('nativeProfileOwner') or gui_sid
        aliases = {
            sid: row.get('nativeSessionId') or sid
            for sid, row in services.sessions.items()
            if row.get('executor') == 'zcode'
            and (row.get('nativeProfileOwner') or sid) == profile_owner
            and (row.get('nativeSessionId') or sid) in deleted
        }
        # Persist the original decision before projection cleanup. A failed
        # metadata write may be retried against the same real native receipt.
        for sid in aliases:
            row = services.sessions[sid]
            row.update(nativeDeleted=True, closed=True, nativeDeletionResult=copy.deepcopy(result))
            for key in ('title', 'titleSource', 'nativeImportDigest', 'importedHistorySource'):
                row.pop(key, None)
            services._write_descriptor(sid)
    if not aliases:
        return result

    storage = NativeStorage(server)
    runs = getattr(server, 'runs', None)
    # Keep the existing History writer's CAS and running-job protection. Its
    # purge operation excludes profile removal; purgeOwned is deliberately not
    # used because native forks can share that actual profile with survivors.
    with storage.lock:
        with runs.lock if runs is not None else nullcontext():
            facts = {(row['workspace'], row['session_id']): row for row in storage._metadata()}
            for sid in aliases:
                fact = facts.get((workspace, sid), {})
                purged = server.history.call({
                    'op': 'purge', 'sessionId': sid,
                    **({'expectedTurnCount': fact['turn_count'], 'expectedUpdatedAt': fact['updated_at']}
                       if fact else {}),
                })
                if runs is not None:
                    runs.forget(purged['removedRunIds'])

        # Capability-only worker operation, mounted on the same original
        # TaskIndexRepo. It is absent from public service methods/describe.
        worker = server.local_features
        if worker is None:
            raise ModelError(503, 'native_deletion_index_unavailable', '原生删除已确认，任务目录清理等待原所有者恢复')
        completed = worker.exchange({'id': uuid4().hex, 'op': 'nativeDeletion',
                                     'params': {'workspace': workspace, 'sessionIds': list(aliases)}})
        if not isinstance(completed, dict) or completed.get('sessionIds') != list(aliases):
            raise ModelError(502, 'native_deletion_index_mismatch', '任务目录没有确认原生回执中的会话清理')

        for sid, native_id in aliases.items():
            path = services.snapshot_path(sid)
            if path != storage._profile(workspace, sid) / 'snapshot.json':
                raise ModelError(409, 'native_snapshot_owner_mismatch', '只读快照不属于当前会话目录')
            if path.is_symlink():
                raise ModelError(409, 'storage_symlink', '原生只读快照不能是符号链接')
            path.unlink(missing_ok=True)
            with services.lock:
                services.snapshot_errors.pop(sid, None)
            # Only the deleted IDs leave the read cache. The shared actor,
            # surviving child snapshots and actual CLI files stay owned by
            # their original native lifetime/deletion owners.
            if actor is not None:
                with actor.lock:
                    for name in ('native_snapshots', 'native_rows'):
                        cache = getattr(actor, name, None)
                        if isinstance(cache, dict):
                            cache.pop(native_id, None)
            services._changed(sid, 'delete')
        if runs is not None:
            with runs.lock:
                runs.history_revision += 1
                runs.lock.notify_all()
    return result
