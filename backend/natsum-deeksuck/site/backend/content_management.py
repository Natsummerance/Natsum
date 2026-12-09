"""Owned-platform content browsing, physical deletion and bounded housekeeping."""
import asyncio
import time
from urllib.parse import quote
from uuid import UUID

from fastapi import Request
from fastapi.responses import FileResponse
from pathlib import Path

from .core import CoreError
from .member_storage import storage_status


async def maintenance(gateway):
    while True:
        await asyncio.to_thread(gateway.store.prune_transients)
        now = time.monotonic()
        gateway.attempts = {peer: [at for at in times if at > now - 300]
            for peer, times in gateway.attempts.items() if times and times[-1] > now - 300}
        if hasattr(gateway, 'registration_attempts'):
            gateway.registration_attempts = {peer: [at for at in times if at > now - 300]
                for peer, times in gateway.registration_attempts.items() if times and times[-1] > now - 300}
        await asyncio.sleep(60)


async def delete_owned_content(gateway, ident, owner, category):
    from .tasks import admission_guard

    store = gateway.store
    async with admission_guard(gateway):
        if ident in gateway.speech_busy:
            raise CoreError('此对话正在生成朗读，请稍后删除', 409, 'content_busy')
        is_conversation = category == 'conversation'
        with store.db() as db:
            if is_conversation:
                row = db.execute('SELECT active_request_id FROM conversations WHERE id=? AND user_id=?',
                                 (ident, owner)).fetchone()
                if not row:
                    raise CoreError('内容不存在', 404, 'content_not_found')
                if row['active_request_id'] or db.execute("""SELECT 1 FROM content
                    WHERE user_id=? AND json_extract(payload,'$.conversation_id')=?
                    AND json_extract(payload,'$.completion.status') IN ('running','unknown')""",
                    (owner, ident)).fetchone():
                    raise CoreError('此对话仍在生成或待核对，请稍后删除', 409, 'content_busy')
                tasks = store.conversation_media_tasks(db, ident, owner)
            else:
                if category == 'content' and db.execute("""SELECT 1 FROM content WHERE id=? AND user_id=?
                        AND json_extract(payload,'$.conversation_id') IS NOT NULL""", (ident, owner)).fetchone():
                    raise CoreError('请删除完整对话，以同步移除所有版本', 409, 'delete_conversation_instead')
                task = store.task(ident, owner) if category == 'content' else None
                tasks = [task] if task else []
        if any(task['payload'].get('status') not in {'completed', 'failed', 'cancelled'} for task in tasks):
            raise CoreError('媒体任务仍在运行、结算或待核对，请稍后删除', 409, 'content_busy')
        removed = 0
        if is_conversation:
            gateway.speech_busy.add(ident)
        try:
            for task in tasks:
                adapter_id = task['payload'].get('_private', {}).get('adapter_task_id')
                if adapter_id:
                    result = await gateway.adapter_call('DELETE',
                        '/internal/jobs/' + quote(adapter_id, safe='') + '/content?owner_id=' + str(owner))
                    removed += int(result.get('removed_bytes', 0))
            removed += store.delete_content(ident, owner, category)
        except ValueError as error:
            code = str(error)
            message = {'content_not_found': '内容不存在', 'content_busy': '内容仍在生成或待核对，请稍后删除',
                'upload_in_use': '此素材仍被生成任务引用，请先删除对应作品',
                'delete_conversation_instead': '请删除完整对话，以同步移除所有版本'}.get(code, '内容路径校验失败，未删除')
            raise CoreError(message, 404 if code == 'content_not_found' else 409, code) from None
        finally:
            if is_conversation:
                gateway.speech_busy.discard(ident)
    return {'success': True, 'removed_bytes': removed, 'ledger_retained': True}


def register_content(app, gateway):
    async def target(ident, category, request, administrator):
        _session, actor = await gateway.member(request, admin=administrator)
        try:
            ident = str(UUID(ident))
        except ValueError:
            raise CoreError('内容不存在', 404, 'content_not_found') from None
        table = {'content': 'content', 'conversation': 'conversations', 'upload': 'uploads'}.get(category)
        if not table:
            raise CoreError('内容类型不正确', 422, 'invalid_content_category')
        with gateway.store.db() as db:
            row = db.execute('SELECT user_id FROM ' + table + ' WHERE id=?', (ident,)).fetchone()
        if not row or (not administrator and int(row['user_id']) != int(actor['id'])):
            raise CoreError('内容不存在', 404, 'content_not_found')
        return ident, int(row['user_id'])

    async def details(ident, category, request, administrator=False):
        ident, owner = await target(ident, category, request, administrator)
        if category == 'conversation':
            from .chat_speech import conversation_clips
            row = gateway.store.conversation(ident, owner, include_deleted=True)
            return {'item': {'id': ident, 'user_id': owner, 'type': 'text', 'category': category,
                             **{key: row[key] for key in ('title', 'model', 'messages', 'created_at')},
                             'artifacts': conversation_clips(gateway.store, ident, owner)}}
        if category == 'upload':
            row = gateway.store.upload(ident, owner)
            prefix = '/api/admin/content' if administrator else '/api/content'
            return {'item': {**{key: row[key] for key in ('id', 'user_id', 'name', 'mime', 'size', 'created_at')},
                'artifacts': [{'name': row['name'], 'mime': row['mime'], 'url': f'{prefix}/{ident}/file'}]}}
        row = gateway.store.content_item(ident, owner)
        payload = row['payload']
        result = {**payload, 'id': ident, 'user_id': owner, 'type': row['kind'], 'category': category,
                  'model': row['model'], 'created_at': row['created_at']}
        if payload.get('completion'):
            result['messages'] = list(payload.get('messages', [])) + [{
                'role': 'assistant', 'content': payload['completion'].get('content', ''),
                'reasoning_content': payload['completion'].get('reasoning_content', '')}]
        return {'item': result}

    async def remove(ident, category, request, administrator=False):
        ident, owner = await target(ident, category, request, administrator)
        return await delete_owned_content(gateway, ident, owner, category)

    @app.get('/api/content')
    async def own_listing(request: Request, kind: str = '', query: str = '', limit: int = 50, offset: int = 0):
        _session, user = await gateway.member(request)
        try:
            result = gateway.store.content_page(user['id'], kind=kind, query=query, limit=limit, offset=offset)
        except ValueError:
            raise CoreError('内容筛选或分页参数不正确', 422, 'invalid_content_filter') from None
        return {**result, 'storage': await asyncio.to_thread(storage_status, gateway.store, user['id'])}

    @app.get('/api/content/{ident}')
    async def own_detail(ident: str, request: Request, category: str = 'content'):
        return await details(ident, category, request)

    @app.get('/api/admin/content/{ident}')
    async def admin_detail(ident: str, request: Request, category: str = 'content'):
        return await details(ident, category, request, True)

    @app.delete('/api/content/{ident}')
    async def own_remove(ident: str, request: Request, category: str = 'content'):
        return await remove(ident, category, request)

    @app.delete('/api/admin/content/{ident}')
    async def admin_remove(ident: str, request: Request, category: str = 'content'):
        return await remove(ident, category, request, True)

    async def upload_file(ident, request, administrator=False):
        ident, owner = await target(ident, 'upload', request, administrator)
        row = gateway.store.upload(ident, owner)
        path = Path(row['path'])
        if (path.resolve() != path or not path.is_relative_to(gateway.store.files.root)
                or not path.is_file() or path.stat().st_size != row['size']):
            raise CoreError('参考素材已不可用', 404, 'content_not_found')
        return FileResponse(path, media_type=row['mime'], filename=row['name'], content_disposition_type='inline')

    @app.get('/api/content/{ident}/file')
    async def own_upload_file(ident: str, request: Request):
        return await upload_file(ident, request)

    @app.get('/api/admin/content/{ident}/file')
    async def admin_upload_file(ident: str, request: Request):
        return await upload_file(ident, request, True)
