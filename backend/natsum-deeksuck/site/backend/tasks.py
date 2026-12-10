"""Native New API task ledger + authenticated loopback adapter capability bridge.

No local wallet, reserve, settlement or refund mutation exists here. A pending
operation is durable before the first New API submission. Unknown outcomes are
never resubmitted; RC47's documented crash window still requires reconciliation.
"""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
import hmac
import ipaddress
import json
import math
import os
from pathlib import Path
import re
import secrets
from urllib.parse import quote
from uuid import UUID, uuid4

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import ValidationError

from .core import CoreError
from .member_storage import require_storage
from .storage import digest, stamp
from .media_plugin import (BRIDGE_PREFIX, FACT_LIMITS, NATIVE_PREFIX, channel_secret,
                           media_bindings, media_model_id, sign_usage)

PUBLIC_TASK = re.compile(r'[A-Za-z0-9][A-Za-z0-9._~-]{0,127}\Z')
ASSET_FIELDS = ('audio_asset_id', 'reference_audio_id', 'first_frame_id', 'last_frame_id')
STATES = {'NOT_START': 'queued', 'SUBMITTED': 'queued', 'QUEUED': 'queued',
          'IN_PROGRESS': 'running', 'SUCCESS': 'completed', 'FAILURE': 'failed', 'UNKNOWN': 'unknown'}


def _uuid(value, label='请求编号'):
    try:
        if not isinstance(value, str):
            raise ValueError()
        return str(UUID(value))
    except (ValueError, TypeError, AttributeError):
        raise CoreError(f'{label}必须为 UUID', 422, 'invalid_idempotency_key') from None


def _row(gateway, ident, owner=None, admin=False):
    ident = _uuid(ident, '任务编号')
    row = gateway.store.task(ident, int(owner or 0), administrator=admin)
    if not row:
        raise CoreError('任务不存在', 404, 'task_not_found')
    return row


def _save(gateway, row, payload):
    gateway.store.save_task(row['id'], row['user_id'], row.get('native_id') or '', payload)
    return dict(row, payload=payload)


def _binding(data):
    if any(key not in {'model', 'provider', 'workflow', 'inputs'} for key in data):
        raise CoreError('任务参数不正确，不接受成员归属或本机路径', 422, 'invalid_task_request')
    bindings = media_bindings()
    ident = data.get('model') or media_model_id(data.get('provider'), data.get('workflow'))
    binding = bindings.get(ident)
    if not binding or (data.get('provider') and data['provider'] != binding['provider']) or (data.get('workflow') and data['workflow'] != binding['workflow']):
        raise CoreError('请选择本平台已登记的媒体工作流', 422, 'invalid_media_model')
    return binding


def _inputs(gateway, binding, data, owner):
    raw = data.get('inputs')
    if not isinstance(raw, dict):
        raise CoreError('工作流输入须为 JSON 对象', 422, 'invalid_provider_inputs')
    raw = deepcopy(raw)
    if 'audio_upload_id' in raw:
        if 'audio_asset_id' in raw:
            raise CoreError('只能指定一个音频素材', 422, 'invalid_input_asset')
        raw['audio_asset_id'] = raw.pop('audio_upload_id')
    # Public API uses owned upload IDs, not raw base64 or arbitrary file paths.
    if raw.get('audio_base64'):
        raise CoreError('请使用上传后的音频素材 ID', 422, 'invalid_input_asset')
    try:
        normalized = binding['schema'].model_validate(raw).model_dump(exclude_none=True)
    except (ValidationError, ValueError, TypeError):
        raise CoreError('输入不符合此固定工作流的参数要求', 422, 'invalid_provider_inputs') from None
    if binding['workflow'] == 'flux3.generate' and normalized.get('negative_prompt'):
        raise CoreError('此工作流不支持负面提示词', 422, 'invalid_provider_inputs')
    if 'reference_image_ids' in normalized:
        normalized['reference_image_ids'] = [_uuid(value, '素材编号') for value in normalized['reference_image_ids']]
    for name in ASSET_FIELDS:
        if normalized.get(name):
            normalized[name] = _uuid(normalized[name], '素材编号')
    references = [(value, 'image/') for value in normalized.get('reference_image_ids', [])]
    references.extend((normalized[name], 'audio/' if name in {'audio_asset_id', 'reference_audio_id'} else 'image/')
                      for name in ASSET_FIELDS if normalized.get(name))
    if len(references) > 8:
        raise CoreError('参考素材数量过多', 422, 'invalid_input_asset')
    files = {}
    root = gateway.store.files.root / str(owner)
    legacy_root = (gateway.state / 'uploads' / str(owner)).resolve()
    for value, expected_mime in references:
        ident = _uuid(value, '素材编号')
        asset = gateway.store.upload(ident, owner)
        if not asset:
            raise CoreError('参考素材不存在或不属于当前成员', 404, 'input_asset_not_found')
        try:
            path = Path(asset['path']).resolve(strict=True)
            if (not (path.is_relative_to(root) or path.is_relative_to(legacy_root))
                    or not path.is_file() or path.stat().st_size != int(asset['size'])):
                raise ValueError()
            if not str(asset.get('mime', '')).startswith(expected_mime):
                raise ValueError()
        except (OSError, ValueError, TypeError):
            raise CoreError('参考素材已不可用，请重新上传', 422, 'invalid_input_asset') from None
        files[ident] = str(path)
    return normalized, files


def busy_member_ids(gateway):
    """Shared admission view; root chat routes may maintain active_chat_owners."""
    owners = set(getattr(gateway, 'active_chat_owners', set()))
    for row in gateway.store.tasks():
        value = row['payload']
        if value.get('status') in {'completed', 'failed', 'cancelled'}:
            continue
        snapshot = value.get('adapter_snapshot', {})
        if snapshot.get('status') in {'complete', 'failed', 'cancelled'} and snapshot.get('billing_outcome') != 'unknown':
            continue
        owners.add(int(row['user_id']))
    return owners


@asynccontextmanager
async def admission_guard(gateway):
    """Hold only for distinct-owner check plus the durable/in-memory claim."""
    lock = gateway.locks.setdefault('platform-admission', asyncio.Lock())
    async with lock:
        yield


async def admin_task_items(gateway, session):
    """Root admin queue can use one dashboard read instead of private payloads."""
    data = await gateway.core.call('GET', '/api/task', session, params={'p': 1, 'page_size': 100})
    native = {item.get('task_id'): item for item in gateway.core.items(data)}
    return [public_task(row, native.get(row['native_id'], {})) for row in gateway.store.tasks()]


def reserved_facts(binding, inputs):
    """Conservative admission quantities, never an invented final charge.

    Unbounded-by-prompt speech/YuE reserves the explicit 3600-second safety
    envelope. Completion MUST supply measured facts and remain inside it.
    """
    kind = binding['type']
    facts = {'count': 1, 'seconds': 0, 'width': 0, 'height': 0, 'frames': 0, 'characters': 0}
    if kind == 'image':
        facts.update(width=inputs['width'], height=inputs['height'])
    elif kind == 'video':
        if binding['provider'] == 'comfy-video':
            facts.update(width=inputs['width'], height=inputs['height'], frames=inputs['duration'] * 24 + 1,
                         seconds=inputs['duration'] + 1)
        else:
            frames = int(inputs.get('frames', inputs.get('length', 0)))
            facts.update(width=inputs['width'], height=inputs['height'], frames=frames,
                         seconds=math.ceil(frames / 8) + 2)
    elif kind == 'music':
        facts['seconds'] = float(inputs['duration']) + 2 if 'duration' in inputs else 3600
    elif kind in {'tts', 'asr'}:
        facts['seconds'] = 3600
        # Output transcript size is unknown at admission; use a stated upper bound.
        facts['characters'] = 1000000 if kind == 'asr' else 0
    return facts


def actual_facts(binding, snapshot, reservation):
    usage = snapshot.get('usage')
    if not isinstance(usage, dict) or usage.get('measurements_complete') is not True:
        return None
    kind = binding['type']
    required = ['count']
    if kind == 'image':
        required += ['width', 'height']
    elif kind == 'video':
        required += ['width', 'height', 'frames', 'duration_seconds']
    elif kind in {'music', 'tts', 'asr'}:
        required += ['duration_seconds']
        if kind == 'asr':
            required += ['transcript_characters']
    if any(key not in usage for key in required):
        return None
    artifacts = snapshot.get('artifacts', [])
    if (not isinstance(artifacts, list) or usage['count'] != len(artifacts)
            or any(not isinstance(item, dict) for item in artifacts)):
        return None
    values = {'count': usage['count'], 'seconds': usage.get('duration_seconds', 0),
              'width': usage.get('width', 0), 'height': usage.get('height', 0),
              'frames': usage.get('frames', 0), 'characters': usage.get('transcript_characters', 0)}
    for key, value in values.items():
        if (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
                or value < 0 or value > FACT_LIMITS[key] or value > reservation[key]
                or key != 'seconds' and int(value) != value):
            return None
    return values


def _artifact_list(snapshot):
    result = []
    for item in snapshot.get('artifacts', [])[:8]:
        key = str(item.get('id', ''))
        if not PUBLIC_TASK.fullmatch(key):
            continue
        mime = str(item.get('media_type', 'application/octet-stream'))
        kind = mime.split('/')[0]
        result.append({'key': key, 'type': kind if kind in {'image', 'video', 'audio'} else 'file',
                       'mime_type': mime, 'name': Path(str(item.get('name', '产物'))).name[:150]})
    return result


def _snapshot(gateway, row, adapter):
    payload = deepcopy(row['payload'])
    binding = media_bindings().get(payload['model'])
    if not binding:
        return pending_review(gateway, row)
    outcome = adapter.get('billing_outcome', 'unknown')
    state = adapter.get('status', 'unknown')
    facts = actual_facts(binding, adapter, payload['reserved_usage']) if state == 'complete' else None
    if state == 'complete' and facts is None:
        state, outcome = 'pending_review', 'unknown'
    elif state in {'interrupted', 'unknown', 'pending_review'} or outcome == 'unknown':
        state, outcome = 'pending_review', 'unknown'
    result = {'task_id': row['id'], 'status': state, 'billing_outcome': outcome,
              'usage': facts, 'error_code': adapter.get('error_code', ''),
              'artifacts': _artifact_list(adapter) if state == 'complete' else []}
    payload['adapter_snapshot'] = result
    if state == 'pending_review':
        payload['status'] = 'unknown'
    _save(gateway, row, payload)
    return result


def pending_review(gateway, row):
    """A 2xx native polling protocol state, never evidence of failure/refund."""
    result = {'task_id': row['id'], 'status': 'pending_review', 'billing_outcome': 'unknown',
              'usage': None, 'artifacts': []}
    payload = deepcopy(row['payload'])
    payload.update(status='unknown', adapter_snapshot=result)
    _save(gateway, row, payload)
    return result


def has_durable_ack(row):
    """Only a response after native insert/reserve acknowledgement permits fallback."""
    payload = row['payload']
    ack = payload.get('_private', {}).get('native_durable_ack', {})
    if ack.get('task_id') == row.get('native_id') and ack.get('acknowledged_at'):
        return True
    # Compatible with the first BFF version: only deliver() wrote this native
    # response before any readback; an owner-authenticated readback is durable too.
    snapshot = payload.get('native_snapshot', {})
    return (bool(row.get('native_id')) and snapshot.get('task_id') == row['native_id']
            and snapshot.get('status') in STATES)


def public_task(row, native=None, *, api=False):
    payload = row['payload']
    native = native or {}
    state = STATES.get(native.get('status'), payload.get('status', 'unknown'))
    snapshot = payload.get('adapter_snapshot', {})
    review = snapshot.get('status') in {'unknown', 'pending_review', 'interrupted'}
    last_native = native or payload.get('native_snapshot', {})
    failure_known = last_native.get('status') == 'FAILURE' or payload.get('definitive_rejection')
    measured_complete = (snapshot.get('status') == 'complete' and snapshot.get('billing_outcome') == 'success'
                         and isinstance(snapshot.get('usage'), dict))
    retrievable = measured_complete and has_durable_ack(row) and not failure_known
    if review:
        state = 'unknown'
    elif retrievable:
        # Generation is complete. The wallet may still be reserved/settling;
        # artifact availability must not imply a zero or final charge.
        state = 'completed'
    if state == 'failed' and snapshot.get('status') == 'cancelled':
        state = 'cancelled'
    if payload.get('status') == 'unknown' and not native and not retrievable:
        state = 'unknown'
    result = {key: payload[key] for key in ('provider', 'workflow', 'model', 'type', 'created_at') if key in payload}
    result.update(id=row['id'], user_id=row['user_id'], operation_id=row['id'], idempotency_key=row['id'], status=state,
                  artifacts=[], progress=None, billing_status='pending')
    progress = native.get('progress')
    if progress is not None and not review:
        try:
            result['progress'] = min(100, max(0, float(str(progress).rstrip('%'))))
        except ValueError:
            pass
    if state in {'completed', 'failed', 'cancelled'} and native.get('status') in {'SUCCESS', 'FAILURE'} and native.get('quota') is not None:
        result['credits'] = int(native['quota']) / 1000
        result['billing_status'] = 'native_reported'
    if result['billing_status'] == 'pending':
        result['billing_message'] = 'Credits 结算待核对'
    if state == 'unknown':
        result['error'] = '任务结果待核对，请勿重复提交。'
    elif state == 'failed':
        result['error'] = ('本机可用内存不足，作品未开始生成。'
                           if snapshot.get('error_code') == 'chat_media_memory_low' else '生成未完成。')
    if state == 'completed' and (retrievable or native.get('status') == 'SUCCESS'):
        for item in snapshot.get('artifacts', []):
            result['artifacts'].append({'id': item['key'], 'name': item['name'], 'mime': item['mime_type'],
                'url': f"{'/v1' if api else '/api'}/tasks/{row['id']}/artifacts/{quote(item['key'], safe='')}/content"})
    return result


def register_task_routes(app, gateway):
    from .server import body
    if not hasattr(gateway, 'media_producers'):
        gateway.media_producers = set()

    def bridge_auth(request):
        # No proxy headers are trusted. Cloudflare/user traffic is not loopback
        # merely because it can set X-Forwarded-For or supply a member API Key.
        try:
            if not request.client or not ipaddress.ip_address(request.client.host).is_loopback:
                raise ValueError()
        except ValueError:
            raise CoreError('此接口仅限本机内部服务', 403, 'internal_only') from None
        expected = 'Bearer ' + channel_secret(gateway)
        provided = request.headers.get('authorization', '')
        if not hmac.compare_digest(provided.encode(), expected.encode()):
            raise CoreError('内部通道验证失败', 401, 'invalid_channel_credential')

    def admission(ident, token):
        row = _row(gateway, ident, admin=True)
        expected = row['payload'].get('_private', {}).get('admission_hash', '')
        if not token or not hmac.compare_digest(digest(token), expected):
            raise CoreError('提交凭证无效', 403, 'invalid_admission')
        return row

    async def adapter_snapshot(row):
        ident = row['payload'].get('_private', {}).get('adapter_task_id')
        if not ident:
            if row['payload'].get('definitive_rejection'):
                return {'task_id': row['id'], 'status': 'failed', 'billing_outcome': 'none', 'artifacts': []}
            if row['payload'].get('adapter_snapshot', {}).get('status') in {'failed', 'cancelled'}:
                return row['payload']['adapter_snapshot']
            return pending_review(gateway, row)
        try:
            value = await gateway.adapter_call('GET', f'/internal/jobs/{quote(ident, safe="")}?owner_id={row["user_id"]}')
        except CoreError:
            # A missing/recovering adapter record is not evidence for a refund.
            return pending_review(gateway, row)
        if not isinstance(value, dict):
            return pending_review(gateway, row)
        return _snapshot(gateway, row, value)

    @app.get(BRIDGE_PREFIX + '/admissions/{ident}')
    async def read_admission(ident: str, request: Request):
        bridge_auth(request)
        row = admission(ident, request.headers.get('x-admission-token', ''))
        public_id = request.headers.get('x-public-task-id', '')
        if not PUBLIC_TASK.fullmatch(public_id):
            raise CoreError('核心任务绑定不正确', 422, 'invalid_task_binding')
        if row['native_id'] and row['native_id'] != public_id:
            raise CoreError('此提交已绑定另一个核心任务，须核对', 409, 'operation_unknown')
        row['native_id'] = public_id
        _save(gateway, row, row['payload'])
        return {'model': row['payload']['model'], 'request_id': row['id'],
                'reserved_usage': row['payload']['reserved_usage']}

    @app.post(BRIDGE_PREFIX + '/jobs')
    async def bridge_submit(request: Request):
        bridge_auth(request)
        data = await body(request)
        row = admission(data.get('request_id'), data.get('admission_token', ''))
        if data.get('model') != row['payload']['model'] or not isinstance(data.get('public_task_id'), str) or not PUBLIC_TASK.fullmatch(data['public_task_id']):
            raise CoreError('任务绑定不正确', 422, 'invalid_task_binding')
        lock = gateway.locks.setdefault('media-bridge:' + row['id'], asyncio.Lock())
        async with lock:
            row = _row(gateway, row['id'], admin=True)
            if row['native_id'] and row['native_id'] != data['public_task_id']:
                raise CoreError('此提交已绑定另一个核心任务，须核对', 409, 'operation_unknown')
            payload = deepcopy(row['payload'])
            private = payload['_private']
            if private.get('adapter_task_id'):
                return await adapter_snapshot(row)
            if private.get('dispatch_started'):
                return pending_review(gateway, row)
            row['native_id'] = data['public_task_id']
            private['dispatch_started'] = True
            _save(gateway, row, payload)
            try:
                job = await gateway.adapter_call('POST', '/internal/jobs', {
                    'owner_id': str(row['user_id']), 'provider': payload['provider'], 'workflow': payload['workflow'],
                    'inputs': payload['inputs'], 'input_files': private['input_files'], 'request_id': row['id'],
                    **({'chat_media': True} if private.get('chat_media') else {})})
            except CoreError as error:
                if error.status < 500:
                    payload['adapter_snapshot'] = {'task_id': row['id'], 'status': 'failed', 'billing_outcome': 'none',
                                                   'error_code': error.code, 'artifacts': []}
                    _save(gateway, row, payload)
                    return payload['adapter_snapshot']
                # Recognized nonterminal protocol keeps native poll failures at
                # zero. BFF presentation remains unknown, never "running".
                return pending_review(gateway, row)
            try:
                if not isinstance(job, dict):
                    return pending_review(gateway, row)
                private['adapter_task_id'] = _uuid(job.get('id'), '内部任务编号')
            except CoreError:
                return pending_review(gateway, row)
            row = _save(gateway, row, payload)
            return _snapshot(gateway, row, job)

    @app.get(BRIDGE_PREFIX + '/jobs/{ident}')
    async def bridge_query(ident: str, request: Request):
        bridge_auth(request)
        try:
            row = _row(gateway, ident, admin=True)
        except CoreError:
            # Native 404/410 refunds, so never use them for an uncertain job.
            return {'task_id': ident, 'status': 'pending_review', 'billing_outcome': 'unknown', 'artifacts': []}
        if not row['payload'].get('_private', {}).get('adapter_task_id') and row['payload'].get('adapter_snapshot'):
            return row['payload']['adapter_snapshot']
        return await adapter_snapshot(row)

    async def identity(request, external=False, needs_key=False):
        if external:
            key, owner = await gateway.identity_for_api(request)
            request.state.token_policy = owner.get('token_usage', {})
            return key, int(owner['user_id']), False, None
        session, user = await gateway.member(request)
        key = await gateway.inference_key(session, user) if needs_key else None
        return key, int(user['id']), int(user.get('role', 1)) >= 10, session

    def model_allowed(request, model, require=False):
        policy = getattr(request.state, 'token_policy', {})
        allowed = not policy.get('model_limits_enabled') or model in policy.get('model_limits', {})
        if require and not allowed:
            raise CoreError('此 API Key 未开放所选媒体模型', 403, 'model_scope_rejected')
        return allowed

    async def native_query(row, key, session=None, administrator=False):
        if not row.get('native_id'):
            return {}
        if session is not None:
            data = await gateway.core.call('GET', '/api/task' if administrator else '/api/task/self', session, params={
                'task_id': row['native_id'], 'p': 1, 'page_size': 100})
            found = next((item for item in gateway.core.items(data) if item.get('task_id') == row['native_id']), None)
            return found or {}
        try:
            response = await gateway.core.client.get('/v1/tasks/' + quote(row['native_id'], safe=''),
                        headers={'Authorization': 'Bearer ' + key, 'Cookie': '', 'Accept': 'application/json'})
            if response.status_code in {401, 403, 404}:
                # identity_for_api already performed live read-only token auth,
                # which allows exhausted balances while rejecting revocation,
                # disabled users and expiry. Ordinary native TokenAuth cannot
                # serve exhausted keys; fall back only to a durable owned ack.
                return {}  # Native insert/crash window requires reconciliation.
            return _relay_json(response)
        except httpx.HTTPError:
            return {}

    async def resolved(row, key, *, external=False, admin=False, session=None, requester=None):
        native = await native_query(row, key, session, administrator=admin and requester != row['user_id'])
        await adapter_snapshot(row)
        row = _row(gateway, row['id'], admin=True)
        if not native and row['payload'].get('definitive_rejection'):
            native = {'status': 'FAILURE'}
        elif not native and not has_durable_ack(row):
            value = deepcopy(row['payload']); value['status'] = 'unknown'; row = _save(gateway, row, value)
        result = public_task(row, native, api=external)
        if result['status'] in {'completed', 'failed', 'cancelled'}:
            payload = deepcopy(row['payload']); payload['status'] = result['status']
            if native:
                payload['native_snapshot'] = native
            _save(gateway, row, payload)
            if result['status'] == 'completed':
                conversation = payload.get('_private', {}).get('conversation_id')
                gateway.store.save_content(row['id'], row['user_id'], payload['type'], payload['model'],
                    {'workflow': payload['workflow'], 'inputs': payload['inputs'], 'artifacts': result['artifacts'],
                     **({'conversation_id': conversation} if conversation else {}),
                     'prompt': payload['inputs'].get('prompt', payload['inputs'].get('caption', payload['inputs'].get('input', '')))})
        return result

    async def submit(request, external=False):
        key, owner, _admin, _session = await identity(request, external, needs_key=True)
        data = await body(request)
        binding = _binding(data)
        model_allowed(request, binding['model'], True)
        ident = _uuid(request.headers.get('idempotency-key') or str(uuid4()))
        return await submit_owned(data, binding, owner, key, ident, external=external)

    async def submit_owned(data, binding, owner, key, ident, *, external=False, conversation=None):
        chat_media = conversation is not None
        inputs, files = _inputs(gateway, binding, data, owner)
        rule = next((row for row in gateway.store.setting('pricing', {}).get('items', [])
                     if (row.get('model_id') or row.get('id')) == binding['model']), None)
        if not rule or not rule.get('configured') or rule.get('enabled') is False:
            raise CoreError('此工作流尚未配置价格，请联系管理员', 409, 'pricing_not_configured')
        providers = await gateway.adapter_call('GET', '/internal/providers')
        provider = next((item for item in providers.get('providers', providers.get('items', [])) if item.get('id') == binding['provider']), None)
        enabled = 'chat_enabled' if chat_media else 'enabled'
        if not provider or provider.get(enabled) is not True or provider.get('supported') is False:
            raise CoreError('此媒体服务尚未开放', 409, 'owner_disabled')
        operation = {'action': 'media_task', 'model': binding['model'], 'provider': binding['provider'],
                     'workflow': binding['workflow'], 'inputs': inputs}
        capability = secrets.token_urlsafe(32)
        payload = {'model': binding['model'], 'provider': binding['provider'], 'workflow': binding['workflow'],
                   'type': binding['type'], 'status': 'pending',
                   'created_at': stamp(), 'inputs': inputs, 'reserved_usage': reserved_facts(binding, inputs),
                   '_private': {'input_files': files, 'admission_hash': digest(capability)}}
        if chat_media:
            operation['chat_media'] = True
            operation['conversation_id'] = conversation
            payload['_private']['chat_media'] = True
            payload['_private']['conversation_id'] = conversation
        async with admission_guard(gateway):
            if conversation and conversation in getattr(gateway, 'compacting', ()):
                raise CoreError('当前对话正在整理上下文，请稍后提交', 409, 'chat_auxiliary_busy')
            try:
                prior = gateway.store.begin_operation(ident, owner, operation)
            except ValueError:
                raise CoreError('此操作编号已用于其他内容', 409, 'idempotency_conflict') from None
            if prior:
                if prior['status'] == 'complete' and prior.get('response'):
                    value = json.loads(prior['response'])
                    if '_http_status' in value:
                        code = value.pop('_http_status'); return JSONResponse(value, status_code=code)
                    return value
                raise CoreError('任务提交待核对，请勿重复提交', 409, 'operation_pending', {'operation_id': ident})
            try:
                require_storage(gateway.store, owner, 4096 + len(json.dumps(payload, ensure_ascii=False).encode()) * 2)
            except CoreError as error:
                failure = {'error': {'code': error.code, 'message': error.message}}
                gateway.store.finish_operation(ident, {**failure, '_http_status': error.status})
                return JSONResponse(failure, status_code=error.status)
            settings = gateway.store.setting('settings', {})
            maximum = min(3, max(1, int(settings.get('max_submitters', 3))))
            busy = busy_member_ids(gateway)
            if owner not in busy and len(busy) >= maximum:
                failure = {'error': {'code': 'submitter_limit', 'message': '当前提交人数已满，请稍后重试'}, '_http_status': 429}
                gateway.store.finish_operation(ident, failure)
                failure.pop('_http_status')
                return JSONResponse(failure, status_code=429)
            gateway.store.save_task(ident, owner, '', payload)
        reservation_for_signature = deepcopy(payload['reserved_usage'])
        async def deliver():
            # Keep the native request alive through its durable response barrier
            # even when the browser disconnects. Process crashes remain unknown.
            try:
                signed_usage = sign_usage(channel_secret(gateway), binding['model'], ident, reservation_for_signature)
                response = await gateway.core.client.post(NATIVE_PREFIX,
                    headers={'Authorization': 'Bearer ' + key, 'Cookie': '', 'Content-Type': 'application/json'},
                    json={'model': binding['model'], 'request_id': ident, 'admission_token': capability,
                          'signed_usage': signed_usage},
                    timeout=httpx.Timeout(60, connect=5))
                value = _relay_json(response)
                native_id = value.get('task_id')
                if not isinstance(native_id, str) or not PUBLIC_TASK.fullmatch(native_id):
                    raise CoreError('核心任务提交结果待核对', 503, 'operation_unknown')
                row = _row(gateway, ident, owner)
                if row['native_id'] and row['native_id'] != native_id:
                    raise CoreError('核心任务身份待核对', 503, 'operation_unknown')
                row['native_id'] = native_id
                payload = deepcopy(row['payload'])
                payload['status'] = ('unknown' if payload.get('adapter_snapshot', {}).get('status') == 'pending_review'
                                     else STATES.get(value.get('status'), 'queued'))
                payload['native_snapshot'] = value
                payload['_private']['native_durable_ack'] = {'task_id': native_id, 'acknowledged_at': stamp()}
                row = _save(gateway, row, payload)
                result = public_task(row, value, api=external)
                gateway.store.finish_operation(ident, result)
                return JSONResponse(result, status_code=202)
            except (httpx.HTTPError, CoreError) as error:
                row = _row(gateway, ident, owner)
                dispatched = bool(row['payload'].get('_private', {}).get('dispatch_started'))
                if isinstance(error, CoreError) and error.status < 500 and not dispatched:
                    payload = deepcopy(row['payload']); payload.update(status='failed', definitive_rejection=True)
                    _save(gateway, row, payload)
                    failure = {'error': {'code': error.code, 'message': error.message}, '_http_status': error.status}
                    gateway.store.finish_operation(ident, failure)
                    failure.pop('_http_status')
                    return JSONResponse(failure, status_code=error.status)
                payload = deepcopy(row['payload']); payload['status'] = 'unknown'; _save(gateway, row, payload)
                raise CoreError('任务提交结果待核对，请勿重复提交', 409, 'operation_unknown', {'operation_id': ident}) from None
        producer = asyncio.create_task(deliver(), name='deeksuck-media-submit-' + ident)
        gateway.media_producers.add(producer)
        def released(task):
            gateway.media_producers.discard(task)
            if not task.cancelled():
                task.exception()  # Observe a disconnected caller's error without logging secrets.
        producer.add_done_callback(released)
        return await asyncio.shield(producer)

    async def generate_for_chat(owner, key, model, inputs, ident, on_accepted, *, conversation, reference=None):
        from adapter.providers import CHAT_MEDIA_WORKFLOWS
        data = {'model': model, 'inputs': inputs}
        binding = _binding(data)
        if (binding['provider'], binding['workflow']) not in CHAT_MEDIA_WORKFLOWS:
            raise CoreError('此工作流暂未接入对话', 422, 'chat_media_not_allowed')
        path = None
        asset = None
        if reference:
            mime, raw = reference
            asset = str(uuid4())
            path = gateway.store.files.path(owner, 'image', 'uploads', asset, suffix='')
            extension = {'image/png': 'png', 'image/jpeg': 'jpg', 'image/webp': 'webp'}[mime]
            with gateway.store.lock:
                require_storage(gateway.store, owner, len(raw))
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                try:
                    with os.fdopen(fd, 'wb') as output:
                        output.write(raw)
                    gateway.store.record_upload(asset, owner, '视频首帧.' + extension, path, mime, len(raw))
                except BaseException:
                    path.unlink(missing_ok=True)
                    raise
            data['inputs'] = inputs | {'first_frame_id': asset}
        try:
            submitted = await submit_owned(data, binding, owner, key, ident, conversation=conversation)
        finally:
            if path and not gateway.store.task(ident, owner):
                with gateway.store.db() as db:
                    db.execute('DELETE FROM uploads WHERE id=? AND user_id=?', (asset, owner))
                path.unlink(missing_ok=True)
        if isinstance(submitted, JSONResponse) and submitted.status_code >= 400:
            error = json.loads(submitted.body).get('error', {})
            raise CoreError(error.get('message', '作品任务未提交'), submitted.status_code, error.get('code', 'media_not_submitted'))
        await on_accepted()
        deadline = asyncio.get_running_loop().time() + 150
        while True:
            result = await resolved(_row(gateway, ident, owner), key)
            if result['status'] in {'completed', 'failed', 'cancelled', 'unknown'}:
                return result
            if asyncio.get_running_loop().time() >= deadline:
                return result
            await asyncio.sleep(2)

    gateway.generate_for_chat = generate_for_chat

    def _relay_json(response):
        try:
            value = response.json()
        except ValueError:
            raise CoreError('核心响应待核对', 502, 'invalid_core_task_response') from None
        if response.is_error or isinstance(value, dict) and value.get('success') is False:
            error = value.get('error', value) if isinstance(value, dict) else {}
            raise CoreError(str(error.get('message', '媒体请求未完成'))[:300], response.status_code if response.is_error else 400,
                            str(error.get('code', 'media_request_failed')))
        value = value.get('data', value) if isinstance(value, dict) else value
        if not isinstance(value, dict):
            raise CoreError('核心任务响应不正确', 502, 'invalid_core_task_response')
        return value

    @app.post('/api/tasks', status_code=202)
    async def member_submit(request: Request):
        return await submit(request)

    @app.post('/v1/tasks', status_code=202)
    async def api_submit(request: Request):
        return await submit(request, True)

    async def listing(request, external=False):
        key, owner, _admin, session = await identity(request, external)
        result = []
        for row in gateway.store.tasks(owner):
            if external and not model_allowed(request, row['payload']['model']):
                continue
            result.append(await resolved(row, key, external=external, session=session, requester=owner))
        return {'items': result}

    @app.get('/api/tasks')
    async def member_list(request: Request):
        return await listing(request)

    @app.get('/v1/tasks')
    async def api_list(request: Request):
        return await listing(request, True)

    async def query(ident, request, external=False):
        key, owner, admin, session = await identity(request, external)
        row = _row(gateway, ident, owner, admin)
        if external:
            model_allowed(request, row['payload']['model'], True)
        return await resolved(row, key, external=external, admin=admin, session=session, requester=owner)

    @app.get('/api/tasks/{ident}')
    async def member_query(ident: str, request: Request):
        return await query(ident, request)

    @app.get('/v1/tasks/{ident}')
    async def api_query(ident: str, request: Request):
        return await query(ident, request, True)

    async def cancel(ident, request, external=False):
        key, owner, admin, session = await identity(request, external)
        row = _row(gateway, ident, owner, admin)
        if external:
            model_allowed(request, row['payload']['model'], True)
        adapter_id = row['payload'].get('_private', {}).get('adapter_task_id')
        if not adapter_id:
            raise CoreError('任务结果待核对，暂不能确认取消', 409, 'operation_unknown')
        try:
            snapshot = await gateway.adapter_call('POST', f'/internal/jobs/{quote(adapter_id, safe="")}/cancel?owner_id={row["user_id"]}')
        except CoreError as error:
            if error.code == 'running_job_cannot_be_preempted':
                raise CoreError('任务已开始，将允许完成并按实际用量结算', 409, error.code) from None
            raise
        _snapshot(gateway, row, snapshot)
        result = await resolved(_row(gateway, ident, admin=True), key, external=external, admin=admin, session=session, requester=owner)
        if snapshot.get('status') == 'cancelled' and result['status'] not in {'cancelled', 'failed'}:
            result['cancel_requested'] = True
        return result

    @app.post('/api/tasks/{ident}/cancel')
    async def member_cancel(ident: str, request: Request):
        return await cancel(ident, request)

    @app.post('/v1/tasks/{ident}/cancel')
    async def api_cancel(ident: str, request: Request):
        return await cancel(ident, request, True)

    async def proxy(request, row, artifact, *, internal=False, external=False, key=None, admin=False):
        if not PUBLIC_TASK.fullmatch(artifact):
            raise CoreError('产物不存在', 404, 'artifact_not_found')
        adapter_id = row['payload'].get('_private', {}).get('adapter_task_id')
        if not adapter_id:
            raise CoreError('产物尚未就绪', 409, 'artifact_not_ready')
        client = gateway.adapter
        path = f'/internal/jobs/{quote(adapter_id, safe="")}/artifacts/{quote(artifact, safe="")}?owner_id={row["user_id"]}'
        headers = {'Authorization': 'Bearer ' + gateway.secret(), 'Cookie': ''}
        if request.headers.get('range'):
            headers['Range'] = request.headers['range']
        # Adapter exposes GET only; HEAD obtains headers without draining media.
        response = await client.send(client.build_request('GET', path, headers=headers), stream=True)
        if response.status_code >= 300 and response.status_code != 304:
            await response.aclose()
            raise CoreError('产物暂时不可用', 404 if response.status_code == 404 else 503, 'artifact_unavailable')
        allowed = {'content-type', 'content-length', 'content-disposition', 'content-range', 'accept-ranges'}
        out = {name: value for name, value in response.headers.items() if name.lower() in allowed}
        out['Cache-Control'] = 'private, no-store'
        if request.method == 'HEAD':
            await response.aclose()
            return Response(status_code=response.status_code, headers=out)
        async def chunks():
            try:
                async for chunk in response.aiter_bytes():
                    yield chunk
            finally:
                await response.aclose()
        return StreamingResponse(chunks(), status_code=response.status_code, headers=out)

    @app.api_route(BRIDGE_PREFIX + '/jobs/{ident}/artifacts/{artifact}', methods=['GET', 'HEAD'])
    async def bridge_content(ident: str, artifact: str, request: Request):
        bridge_auth(request)
        row = _row(gateway, ident, admin=True)
        return await proxy(request, row, artifact, internal=True)

    async def download(ident, artifact, request, external=False):
        key, owner, admin, session = await identity(request, external)
        row = _row(gateway, ident, owner, admin)
        if external:
            model_allowed(request, row['payload']['model'], True)
        value = await resolved(row, key, external=external, admin=admin, session=session, requester=owner)
        if value['status'] != 'completed' or not any(item['id'] == artifact for item in value['artifacts']):
            raise CoreError('产物尚未就绪或不存在', 404, 'artifact_not_found')
        return await proxy(request, row, artifact, external=external, key=key, admin=admin and owner != row['user_id'])

    @app.api_route('/api/tasks/{ident}/artifacts/{artifact}/content', methods=['GET', 'HEAD'])
    async def member_download(ident: str, artifact: str, request: Request):
        return await download(ident, artifact, request)

    @app.api_route('/v1/tasks/{ident}/artifacts/{artifact}/content', methods=['GET', 'HEAD'])
    async def api_download(ident: str, artifact: str, request: Request):
        return await download(ident, artifact, request, True)
