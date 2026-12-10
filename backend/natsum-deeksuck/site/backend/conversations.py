"""Per-member conversations created on this platform, never imported histories."""
from uuid import UUID, uuid4

from fastapi import Request

from .core import CoreError
from .member_storage import require_storage


def identifier(value):
    try:
        if not isinstance(value, str):
            raise ValueError()
        return str(UUID(value))
    except (ValueError, AttributeError, TypeError):
        raise CoreError('对话不存在', 404, 'conversation_not_found') from None


def public(row, full=False, persona=None):
    from .personas import summary
    keys = ('id', 'title', 'model', 'created_at', 'updated_at', 'active_request_id', 'selected_request_id')
    result = {key: row.get(key) for key in keys}
    result['persona'] = summary(persona)
    if full:
        result['messages'] = row['messages']
    return result


def own(gateway, ident, owner, include_deleted=False):
    row = gateway.store.conversation(identifier(ident), owner, include_deleted)
    if not row:
        raise CoreError('对话不存在', 404, 'conversation_not_found')
    return row


def register_conversations(app, gateway):
    from .server import ROOT, body
    import json

    @app.get('/api/conversations')
    async def listing(request: Request):
        from .personas import summary
        _sess, user = await gateway.member(request)
        return {'items': [dict(row, persona=summary(
            gateway.personas.for_conversation(user['id'], row['id']))) for row in gateway.store.conversations(user['id'])]}

    @app.post('/api/conversations')
    async def create(request: Request):
        _sess, user = await gateway.member(request)
        data = await body(request)
        catalog = json.loads((ROOT / 'configs/llm-catalog.json').read_text())['models']
        selected = next((m for m in catalog if data.get('model') in {m['id'], m['model_id']}), None)
        if data.get('model') and not selected:
            raise CoreError('请选择本平台的模型', 422, 'invalid_model')
        title = data.get('title', '新对话')
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100:
            raise CoreError('对话名称须为 1–100 字', 422, 'invalid_conversation_title')
        if len(gateway.store.conversations(user['id'])) >= 200:
            raise CoreError('对话数量已达 200，请先整理旧对话', 409, 'conversation_limit')
        persona = gateway.personas.get(user['id'], data['persona_id']) if data.get('persona_id') is not None else None
        require_storage(gateway.store, user['id'], 1024 + len(json.dumps(persona, ensure_ascii=False).encode()))
        row = gateway.store.create_conversation(str(uuid4()), user['id'], selected['model_id'] if selected else '', title.strip(), persona=persona)
        return {'item': public(row, True, persona)}

    @app.get('/api/conversations/{ident}')
    async def read(ident: str, request: Request):
        _sess, user = await gateway.member(request)
        return {'item': public(own(gateway, ident, user['id']), True, gateway.personas.for_conversation(user['id'], ident))}

    @app.patch('/api/conversations/{ident}')
    async def rename(ident: str, request: Request):
        _sess, user = await gateway.member(request)
        row = own(gateway, ident, user['id'])
        data = await body(request)
        title = data.get('title')
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 100 or set(data) != {'title'}:
            raise CoreError('对话名称须为 1–100 字', 422, 'invalid_conversation_title')
        gateway.store.rename_conversation(row['id'], user['id'], title.strip())
        return {'item': public(own(gateway, ident, user['id']), True, gateway.personas.for_conversation(user['id'], ident))}

    @app.delete('/api/conversations/{ident}')
    async def remove(ident: str, request: Request):
        from .content_management import delete_owned_content
        _sess, user = await gateway.member(request)
        row = own(gateway, ident, user['id'])
        return await delete_owned_content(gateway, row['id'], user['id'], 'conversation')

    @app.post('/api/conversations/{ident}/restore')
    async def restore(ident: str, request: Request):
        _sess, user = await gateway.member(request)
        row = own(gateway, ident, user['id'], True)
        gateway.store.restore_conversation(row['id'], user['id'])
        return {'item': public(own(gateway, ident, user['id']), True, gateway.personas.for_conversation(user['id'], ident))}

    @app.get('/api/conversations/{ident}/branches')
    async def branches(ident: str, request: Request):
        _sess, user = await gateway.member(request)
        row = own(gateway, ident, user['id'])
        return {'items': gateway.store.conversation_branches(row['id'], user['id'])}

    @app.post('/api/conversations/{ident}/branches/{request_id}/select')
    async def select_branch(ident: str, request_id: str, request: Request):
        _sess, user = await gateway.member(request)
        row = own(gateway, ident, user['id'])
        saved = gateway.store.content_item(identifier(request_id), user['id'])
        if not saved or saved['kind'] != 'text' or saved['payload'].get('conversation_id') != row['id']:
            raise CoreError('对话版本不存在', 404, 'branch_not_found')
        if saved['payload'].get('completion', {}).get('status') not in {'complete', 'stopped'}:
            raise CoreError('此版本尚未完成或待核对', 409, 'branch_not_ready')
        try:
            gateway.store.select_conversation_branch(row['id'], user['id'], saved)
        except ValueError:
            raise CoreError('此对话仍在生成或待核对，请稍后选择版本', 409, 'conversation_busy') from None
        return {'item': public(own(gateway, ident, user['id']), True, gateway.personas.for_conversation(user['id'], ident))}
