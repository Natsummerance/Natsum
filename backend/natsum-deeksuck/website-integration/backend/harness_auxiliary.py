"""Account-scoped thin access to the existing on-demand 9B auxiliary services."""
import asyncio
import json
from pathlib import Path

import anyio
import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.background import BackgroundTask

from . import chat_auxiliary
from .core import CoreError
from .harness_activity import begin_activity

MAX_BYTES = 32 * 1024 * 1024
HEADERS = {'Cache-Control': 'private, no-store, no-transform', 'X-Accel-Buffering': 'no'}


class AuxiliaryAccess:
    def __init__(self):
        self.config_path = chat_auxiliary.CONFIG
        self.transport = None  # Explicitly replaceable by isolated protocol fixtures.
        self.owners = set()

    def config(self):
        try:
            cfg = json.loads(Path(self.config_path).read_text())
            if not isinstance(cfg['model_id'], str) or type(cfg['port']) is not int or not 1 <= cfg['port'] <= 65535:
                raise ValueError()
            for name in ('max_output_tokens', 'native_context_tokens', 'pipeline_context_tokens',
                         'request_timeout_seconds', 'max_request_bytes'):
                if type(cfg[name]) is not int or cfg[name] <= 0:
                    raise ValueError()
            return cfg
        except (OSError, ValueError, KeyError, TypeError):
            raise CoreError('辅助模型配置暂不可用', 503, 'auxiliary_unavailable') from None

    def reserve(self, owner):
        # No unbounded queue of private conversation text. The event loop owns
        # this set, and no await occurs between checking and reserving it.
        if self.owners:
            raise CoreError('辅助模型忙碌，请稍后重试', 429, 'auxiliary_busy', {'retry_after': 2})
        self.owners.add(int(owner))

    def release(self, owner):
        self.owners.discard(int(owner))


async def payload(request, maximum):
    raw = bytearray()
    async for chunk in request.stream():
        if len(raw) + len(chunk) > maximum:
            raise CoreError('辅助请求内容过大', 413, 'request_too_large')
        raw.extend(chunk)
    try:
        value = json.loads(raw)
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, UnicodeDecodeError):
        raise CoreError('辅助请求格式无效', 422, 'invalid_auxiliary_request') from None


def compact_payload(value, cfg):
    messages = value.get('messages')
    if value.get('model') != cfg['model_id']:
        raise CoreError('此入口仅供已配置的辅助模型使用', 422, 'invalid_auxiliary_model')
    if (not isinstance(messages, list) or not messages or len(messages) > 100000
        or any(not isinstance(m, dict) or m.get('role') not in {'system', 'developer', 'user', 'assistant', 'tool', 'function'}
               or not isinstance(m.get('content', ''), (str, list, type(None))) for m in messages)):
        raise CoreError('需要有效的 OpenAI 消息数组', 422, 'invalid_auxiliary_request')
    cap = value.get('max_completion_tokens', value.get('max_tokens', cfg['max_output_tokens']))
    if type(cap) is not int or not 1 <= cap <= cfg.get('max_allowed_output_tokens', cfg['max_output_tokens']):
        raise CoreError('辅助输出上限无效', 422, 'invalid_auxiliary_request')
    stream = value.get('stream', False)
    if not isinstance(stream, bool) or any(k in value for k in ('model_path', 'base_url', 'worker_python', 'service_url')):
        raise CoreError('辅助请求字段无效', 422, 'invalid_auxiliary_request')
    return {'model': cfg['model_id'], 'messages': messages, 'max_tokens': cap, 'stream': stream,
            'chat_template_kwargs': {'enable_thinking': False}}


def prepare_compactor():
    from .aux_worker_pool import shutdown_pool
    from configs.context_compactor_control import ensure
    # close() waits for the pool's task lock; it never interrupts an active
    # composer. The Broker remains responsible for its own worker and cleanup.
    shutdown_pool()
    return ensure()


async def title_proxy(text, cfg, service):
    await asyncio.to_thread(prepare_compactor)
    async with httpx.AsyncClient(base_url=f'http://127.0.0.1:{cfg["port"]}', transport=service.transport,
        timeout=httpx.Timeout(180, connect=5), trust_env=False, follow_redirects=False) as client:
        response = await client.post('/v1/auxiliary/title', json={'text': text})
        if response.status_code != 200 or len(response.content) > 64 * 1024:
            raise RuntimeError('auxiliary_title_unavailable')
        value = response.json()
        title = value.get('title')
        if (value.get('model') != cfg['model_id'] or (title is not None
            and (not isinstance(title, str) or not 1 <= len(title) <= 128))):
            raise ValueError('invalid_auxiliary_title')
        return title


def register_auxiliary_routes(app, gateway):
    service = AuxiliaryAccess()
    gateway.harness_auxiliary = service

    @app.get('/api/harness/auxiliary')
    async def metadata(request: Request):
        await gateway.member(request)
        cfg = service.config()
        return JSONResponse({'model': cfg['model_id'], 'modelId': cfg['model_id'],
            'defaultMaxTokens': cfg['max_output_tokens'],
            'maxAllowedTokens': cfg.get('max_allowed_output_tokens', cfg['max_output_tokens']),
            'nativeContextTokens': cfg['native_context_tokens'], 'pipelineContextTokens': cfg['pipeline_context_tokens'],
            'tasks': ['title', 'compact'], 'onDemand': True, 'autoRelease': True,
            'thinking': False, 'api': 'openai-completions'}, headers=HEADERS)

    @app.post('/api/harness/auxiliary/title')
    async def title(request: Request):
        _session, user = await gateway.member(request)
        value = await payload(request, 64 * 1024)
        text = value.get('text')
        if set(value) != {'text'} or not isinstance(text, str) or not text.strip() or len(text) > 4096:
            raise CoreError('标题需要有效的首条消息', 422, 'invalid_auxiliary_request')
        cfg = service.config()
        service.reserve(user['id'])
        end_activity = begin_activity(gateway, user['id'])
        task = asyncio.create_task(title_proxy(text, cfg, service))
        gateway.title_tasks.add(task)
        def finished(done):
            service.release(user['id'])
            end_activity()
            gateway.title_tasks.discard(done)
            if not done.cancelled():
                done.exception()  # Consume an error after a disconnected caller.
        task.add_done_callback(finished)
        try:
            result = await asyncio.shield(task)
            return JSONResponse({'title': result, 'model': cfg['model_id']}, headers=HEADERS)
        except (httpx.HTTPError, OSError, ValueError, RuntimeError):
            raise CoreError('辅助标题暂未完成，原标题保留', 503, 'auxiliary_unavailable') from None

    @app.post('/api/harness/auxiliary/v1/chat/completions')
    async def compact(request: Request):
        _session, user = await gateway.member(request)
        cfg = service.config()
        value = compact_payload(await payload(request, min(MAX_BYTES, cfg['max_request_bytes'])), cfg)
        service.reserve(user['id'])
        end_activity = begin_activity(gateway, user['id'])
        client = response = None
        closed = False
        async def finish():
            nonlocal closed
            if closed:
                return
            closed = True
            with anyio.CancelScope(shield=True):
                try:
                    if response is not None:
                        await response.aclose()
                finally:
                    try:
                        if client is not None:
                            await client.aclose()
                    finally:
                        service.release(user['id'])
                        end_activity()
        try:
            await asyncio.to_thread(prepare_compactor)
            # The existing Broker performs its own slot, memory and worker
            # lifetime checks. Do not create another model scheduler here.
            client = httpx.AsyncClient(base_url=f'http://127.0.0.1:{cfg["port"]}', transport=service.transport,
                timeout=httpx.Timeout(cfg['request_timeout_seconds'] + 10, connect=5), trust_env=False, follow_redirects=False)
            upstream = client.build_request('POST', '/v1/chat/completions', json=value,
                headers={'Content-Type': 'application/json', 'Accept': 'text/event-stream' if value['stream'] else 'application/json'})
            response = await client.send(upstream, stream=True)
            if response.status_code != 200:
                raise CoreError('辅助压缩暂未完成，原始会话保留', 503, 'auxiliary_unavailable')
        except BaseException as error:
            await finish()
            if isinstance(error, (httpx.HTTPError, OSError, ValueError, RuntimeError)):
                raise CoreError('辅助压缩暂未完成，原始会话保留', 503, 'auxiliary_unavailable') from None
            raise

        async def chunks():
            try:
                async for chunk in response.aiter_bytes():
                    if await request.is_disconnected():
                        break
                    yield chunk
            finally:
                await finish()
        return StreamingResponse(chunks(), media_type=response.headers.get('content-type', 'application/json'), headers=HEADERS,
                                 background=BackgroundTask(finish))
