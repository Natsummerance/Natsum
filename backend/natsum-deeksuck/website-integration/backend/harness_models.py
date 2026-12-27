"""Native model protocols for the website's first-party Natsum client.

Use the existing member session and metered inference key. Code, tool calls,
native compaction and streaming stay in the original protocol; this endpoint
does not turn a coding request into a website chat or retain its transcript.
"""
import httpx
import anyio
import json
import importlib.util
from pathlib import Path
from fastapi import Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask
from .core import CoreError
from .harness_activity import begin_activity

PROTOCOLS = frozenset(("chat/completions", "responses", "responses/compact", "messages", "messages/count_tokens"))


def pi_client_policy():
    # Reuse the Natsum reader's explicit metadata projection. No Pi API key,
    # headers, settings blob or conversation file crosses this boundary.
    path = Path(__file__).resolve().parents[2] / 'Natsum/backend/natsum-service/pi_config.py'
    if not path.is_file():
        return {}
    try:
        spec = importlib.util.spec_from_file_location('deeksuck_safe_pi_policy', path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module.safe_client_config()
    except (OSError, ValueError, TypeError, KeyError):
        return {}


def apply_pi_budget(item, policy):
    matches = [row for row in policy.get('models', []) if isinstance(row, dict) and row.get('id') == item['id']]
    if not matches:
        return item
    physical = item.get('backendContextWindow', item.get('contextWindow'))
    default_output = item.get('backendDefaultOutputTokens', item.get('maxOutputTokens'))
    if type(physical) is int and physical > 0:
        item['backendContextWindow'] = physical
    if type(default_output) is int and default_output > 0:
        item['backendDefaultOutputTokens'] = default_output
    contexts = [row['contextWindow'] for row in matches if type(row.get('contextWindow')) is int and row['contextWindow'] > 0]
    if contexts:
        if type(physical) is int and physical > 0:
            contexts.append(physical)
        item['contextWindow'] = min(contexts)
    outputs = [row['maxTokens'] for row in matches if type(row.get('maxTokens')) is int and row['maxTokens'] > 0]
    if outputs:
        for limit in (physical, item.get('hardMaxOutputTokens')):
            if type(limit) is int and limit > 0:
                outputs.append(limit)
        # A backend's default max_tokens is not its generation hard limit.
        item['maxOutputTokens'] = min(outputs)
    effort = policy.get('defaultThinkingLevel')
    effort = 'xhigh' if effort == 'max' else effort
    if effort in item.get('efforts', []):
        item['defaultEffort'] = effort
    item['clientPolicy'] = 'Pi'
    return item


def register_harness_routes(app, gateway):
    @app.get('/api/harness/models')
    async def models(request: Request):
        await gateway.member(request)
        rows = await gateway.models()
        from .server import ROOT
        try:
            catalog = {m['model_id']: m for m in json.loads((ROOT / 'configs/llm-catalog.json').read_text())['models']}
        except (OSError, ValueError, KeyError, TypeError):
            catalog = {}
        result = []
        pi_policy = pi_client_policy()
        for row in rows:
            if row.get('type') != 'text' or not row.get('enabled', True) or not row.get('available', True):
                continue
            model_id = row.get('model_id')
            if not isinstance(model_id, str):
                continue
            reference = catalog.get(model_id, {})
            efforts = row.get('reasoning_efforts', row.get('efforts'))
            if not isinstance(efforts, list):
                levels = row.get('thinking_levels') or reference.get('thinking_levels') or {}
                efforts = list(dict.fromkeys(levels.values())) if isinstance(levels, dict) else []
            if not isinstance(efforts, list):
                efforts = []
            efforts = [e for e in efforts if isinstance(e, str) and e != 'none']
            item = {'id': model_id, 'name': row.get('name') or row.get('title') or model_id,
                    'provider': 'DeekSuck', 'service': 'deeksuck', 'engine': 'DeekSuck',
                    'loaded': row.get('loaded') is True, 'loading': row.get('loading') is True,
                    'efforts': efforts, 'defaultEffort': row.get('default_effort', row.get('thinking')) if row.get('default_effort', row.get('thinking')) in efforts else (efforts[-1] if efforts else None)}
            if 'vision' in (row.get('capabilities') or ()):
                item['inputFormats'] = ['text', 'image']
            for source, target in (('context_window', 'contextWindow'), ('context_length', 'contextWindow'),
                                   ('max_output_tokens', 'maxOutputTokens'), ('max_tokens', 'maxOutputTokens')):
                value = row.get(source) or reference.get(source)
                if type(value) is int and value > 0:
                    item[target] = value
            for source, target in (('hard_max_output_tokens', 'hardMaxOutputTokens'),
                                   ('hardMaxOutputTokens', 'hardMaxOutputTokens'),
                                   ('backendContextWindow', 'backendContextWindow')):
                value = row.get(source)
                if type(value) is int and value > 0:
                    item[target] = value
            result.append(apply_pi_budget(item, pi_policy))
        return {'models': result}

    @app.post('/api/harness/v1/{protocol:path}')
    async def inference(protocol: str, request: Request):
        if protocol not in PROTOCOLS:
            raise CoreError('不支持的原生模型协议', 404, 'unsupported_protocol')
        session, user = await gateway.member(request)
        # 保留原生工具、图像和压缩请求体，不能套入网站聊天的文本参数白名单。
        from .server import body
        payload = await body(request)
        if not isinstance(payload, dict) or not isinstance(payload.get('model'), str):
            raise CoreError('需要模型和有效请求体', 422, 'invalid_model_request')
        allowed = {m['model_id'] for m in await gateway.models()
                   if m.get('type') == 'text' and m.get('enabled', True) and m.get('available', True) and m.get('loaded')}
        if payload['model'] not in allowed:
            raise CoreError('所选模型暂不可用', 409, 'model_unavailable')
        # The pinned New API disables count_tokens. Tokenization does not
        # generate billable output; use the existing trusted local adapter.
        counting=protocol=='messages/count_tokens'
        key = gateway.secret() if counting else await gateway.inference_key(session, user)
        client=gateway.adapter if counting else gateway.core.client
        headers = {'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json', 'Cookie': ''}
        upstream = client.build_request('POST', '/v1/' + protocol, headers=headers, json=payload,
            timeout=httpx.Timeout(None, connect=15))
        end_activity = begin_activity(gateway, user['id'])
        try:
            response = await client.send(upstream, stream=True)
        except BaseException:
            end_activity()
            raise
        closed = False
        async def finish():
            nonlocal closed
            if closed:
                return
            closed = True
            with anyio.CancelScope(shield=True):
                try:
                    await response.aclose()
                finally:
                    end_activity()
        forwarded = {k: v for k, v in response.headers.items()
                     if k.lower() in {'content-type', 'x-request-id', 'request-id', 'retry-after'}}
        forwarded.update({'Cache-Control': 'no-store', 'X-Accel-Buffering': 'no'})

        async def stream():
            try:
                async for chunk in response.aiter_bytes():
                    if await request.is_disconnected():
                        break
                    yield chunk
            finally:
                await finish()
        return StreamingResponse(stream(), status_code=response.status_code, headers=forwarded,
                                 background=BackgroundTask(finish))
