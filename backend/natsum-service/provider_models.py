"""Execute saved original ProviderRegistry models without exporting credentials."""
import copy
import json
import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode, quote
from omlx import OmlxBridge, ModelError


def provider_worker(owner):
    from local_features import LocalFeatures
    owner = getattr(owner, 'owner', owner)
    with owner.local_features_lock:
        if owner.local_features is None:
            owner.local_features = LocalFeatures(owner.workspace.root, owner.data_root,
                                                 owner.origin, owner.feature_account)
        return owner.local_features


def preferred_effort(levels):
    return next((level for level in ('high', 'enabled', 'xhigh', 'max', 'medium', 'low')
                 if level in levels), next((level for level in levels
                 if level not in ('disabled', 'none', 'off')), levels[0] if levels else None))


def model_view(row):
    config = row['modelConfig']
    properties, specs = config['properties'], config['optionSpecs']
    levels = list(specs['reasoningLevel']['values'])
    formats = properties['inputFormat']
    return {'id': row['modelId'], 'provider': row['providerId'], 'service': 'personal',
            'providerName': row.get('providerName') or row['providerId'],
            'name': row['modelId'], 'label': row.get('providerName', row['providerId']) + '/' + row['modelId'],
            'loaded': True, 'loading': False, 'efforts': levels,
            'defaultEffort': preferred_effort(levels),
            'contextWindow': properties['contextWindow'],
            'maxOutputTokens': specs['maxOutputTokens']['max'],
            'apiType': row['providerConfig']['api']['type'],
            'inputFormats': [kind for kind in ('text', 'image', 'video', 'audio', 'pdf')
                             if formats.get('supports' + kind.title())],
            'supportsToolCall': properties['supportsToolCall'],
            'supportsJsonSchemaOutput': properties['supportsJsonSchemaOutput'],
            'supportsNativeWebSearch': properties['supportsNativeWebSearch']}


class ProviderModels(OmlxBridge):
    apply_pi_policy = False
    personal_registry = True

    def __init__(self, owner, route=None):
        super().__init__(1, '', '', '')
        self.owner, self.route = owner, copy.deepcopy(route)

    def routes(self):
        return [self.route] if self.route else provider_worker(self.owner).provider_call('listRoutes')

    def models(self):
        return [model_view(row) for row in self.routes()]

    def select(self, provider, model, effort=None):
        args = {'providerId': provider, 'modelId': model}
        if effort is not None:
            args['options'] = {'reasoningLevel': effort}
        row = provider_worker(self.owner).provider_call('resolveRoute', args)
        return ProviderModels(self.owner, row)

    def endpoint(self, active=None):
        if active is not None and hasattr(active, 'service_endpoint'):
            return active.service_endpoint
        if self.route is None:
            raise ModelError(409, 'model_required', '需要先选择已登记模型')
        base = self.route['providerConfig']['api']['baseUrl']
        parts = urlsplit(base)
        if (parts.scheme not in ('http', 'https') or not parts.hostname or parts.username
                or parts.password or parts.fragment or any(ord(c) < 32 for c in base)):
            raise ModelError(400, 'invalid_endpoint', '模型 API 地址无效')
        try:
            port = parts.port or (443 if parts.scheme == 'https' else 80)
        except ValueError as error:
            raise ModelError(400, 'invalid_endpoint', '模型 API 端口无效') from error
        return {'scheme': parts.scheme, 'host': parts.hostname, 'port': port,
                'prefix': parts.path.rstrip('/'), 'query': parts.query, 'url': base}

    def request_path(self, path, active=None):
        target = self.endpoint(active)
        protocol = self.route['providerConfig']['api']['type']
        incoming = urlsplit(path)
        prefix, suffix = target['prefix'], incoming.path
        if protocol.startswith('google-'):
            for version in ('/v1beta', '/v1'):
                if suffix.startswith(version + '/'):
                    suffix = suffix[len(version):]
                    if not prefix.endswith(('/v1', '/v1beta')):
                        prefix += version
                    break
        elif suffix.startswith('/v1/'):
            resource = suffix[3:]
            # Both an API origin and an exact endpoint may be pasted in Gloom.
            # Preserve vendor versions such as /api/v4 and /openai/v1.
            base = {'openai-chat-completions': '/chat/completions', 'openai-responses': '/responses',
                    'anthropic-messages': '/messages'}[protocol]
            if prefix.endswith(base) and (resource == base or resource.startswith(base + '/')):
                suffix = resource[len(base):]
            elif re.search(r'/v[0-9]+(?:[.][0-9]+)?(?:beta[0-9]*)?$', prefix, re.I):
                suffix = resource
        query = parse_qsl(target.get('query', ''), keep_blank_values=True)
        # A Google SDK may put our private relay key in its query. The actual
        # provider credential is applied below as its native auth header.
        query += [(key, value) for key, value in parse_qsl(incoming.query, keep_blank_values=True)
                  if not (protocol.startswith('google-') and key == 'key')]
        return urlunsplit(('', '', prefix + suffix, urlencode(query), ''))

    def _headers(self, active=None):
        if active is not None and hasattr(active, 'service_headers'):
            return active.service_headers
        config = self.route['providerConfig']
        key, protocol = config['access']['apiKey'], config['api']['type']
        headers = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        if protocol == 'anthropic-messages':
            headers.update({'x-api-key': key, 'anthropic-version': '2023-06-01'})
        elif protocol.startswith('google-'):
            headers['x-goog-api-key'] = key
        else:
            headers['Authorization'] = 'Bearer ' + key
        headers.update(config['api'].get('headers') or {})
        return headers

    def begin(self, params, *, route=None):
        # Some registry models expose only "none". It is a real selection in
        # the provider's mapping, not an attempt to disable oMLX reasoning.
        selected = params.get('effort')
        model = model_view(self.route)
        neutral = selected == 'none' and selected in model['efforts']
        active, payload = super().begin({**params, 'effort': None} if neutral else params, route=route)
        if neutral or payload.get('reasoning_effort') == 'none':
            payload.pop('reasoning_effort', None)
        active.model_api_type = self.route['providerConfig']['api']['type']
        active.native_model_config = copy.deepcopy(self.route['modelConfig'])
        active.model_option_values = {'reasoningLevel': selected or model['defaultEffort'],
                                      'maxOutputTokens': params.get('maxOutputTokens') or active.model_limits['maxOutputTokens']}
        return active, payload

    def map_payload(self, payload, active):
        values = dict(active.model_option_values)
        limits = [payload.get(key) for key in ('max_tokens', 'max_completion_tokens', 'max_output_tokens')]
        for name, field in (('generationConfig', 'maxOutputTokens'), ('generation_config', 'max_output_tokens')):
            config = payload.get(name)
            if isinstance(config, dict):
                limits.append(config.get(field))
        limits = [value for value in limits if type(value) is int and value > 0]
        if limits:
            values['maxOutputTokens'] = min(values['maxOutputTokens'], *limits)
        reasoning = payload.get('reasoning')
        effort = payload.get('reasoning_effort') or (reasoning.get('effort') if isinstance(reasoning, dict) else None)
        if effort in active.native_model_config['optionSpecs']['reasoningLevel']['values']:
            values['reasoningLevel'] = effort
        # The kernel and provider can use mutually exclusive names for the
        # same limit. Let the original provider map choose the wire field.
        outgoing = payload
        if active.model_api_type == 'openai-chat-completions':
            outgoing = {k: v for k, v in payload.items()
                        if k not in ('max_tokens', 'max_completion_tokens', 'max_output_tokens', 'reasoning_effort')}
        return provider_worker(self.owner).provider_call('mapRequest', {
            'specs': active.native_model_config['optionSpecs'],
            'values': values, 'body': outgoing})

    def stream(self, request_id, active, payload):
        # The text-only port is separate from native agent loops and never
        # creates synthetic sessions, tool turns or a second history writer.
        protocol = active.model_api_type
        messages = payload['messages']
        if protocol == 'openai-chat-completions':
            body = {key: value for key, value in payload.items() if key not in ('reasoning_effort', 'max_tokens')}
            body = self.map_payload(body, active)
            yield from super().stream(request_id, active, body)
            return
        if protocol == 'anthropic-messages':
            path = '/v1/messages'
            body = {'model': payload['model'], 'messages': messages, 'stream': True,
                    'max_tokens': active.model_option_values['maxOutputTokens']}
        elif protocol == 'openai-responses':
            path = '/v1/responses'
            body = {'model': payload['model'], 'input': messages, 'stream': True}
        elif protocol == 'google-generative-ai':
            path = '/v1beta/models/' + quote(payload['model'], safe='') + ':streamGenerateContent?alt=sse'
            body = {'contents': [{'role': 'model' if item['role'] == 'assistant' else 'user',
                                 'parts': [{'text': item['content']}]} for item in messages]}
        elif protocol == 'google-interactions':
            path = '/v1beta/interactions'
            body = {'model': payload['model'], 'input': messages[-1]['content'], 'stream': True}
        else:
            raise ModelError(400, 'unsupported_model_protocol', '模型协议未受支持')
        body = self.map_payload(body, active)
        client = self.connection(timeout=120, active=active)
        try:
            client.connect()
            active.bind(client)
            client.request('POST', self.request_path(path, active),
                           json.dumps(body, ensure_ascii=False).encode(), self._headers(active))
            response = client.getresponse()
            if response.status != 200:
                raise ModelError(502, 'backend_error', '模型 API 返回 HTTP ' + str(response.status))
            data, name, completed, usage = [], '', False, {}
            while not active.cancelled.is_set():
                line = response.readline(8 * 1024 * 1024 + 1)
                if len(line) > 8 * 1024 * 1024:
                    raise ModelError(502, 'backend_error', '模型输出帧过大')
                if not line:
                    break
                line = line.decode('utf-8').rstrip('\r\n')
                if line.startswith('event:'):
                    name = line[6:].strip()
                elif line.startswith('data:'):
                    data.append(line[5:].lstrip())
                elif not line and data:
                    raw, data = '\n'.join(data), []
                    if raw == '[DONE]':
                        continue
                    event = json.loads(raw)
                    kind = event.get('type') or event.get('event_type') or name
                    if 'error' in event or kind in ('error', 'response.failed', 'interaction.failed'):
                        raise ModelError(502, 'backend_error', '模型流返回错误')
                    if protocol == 'anthropic-messages':
                        delta = event.get('delta', {})
                        if delta.get('type') == 'text_delta':
                            yield {'kind': 'text', 'text': delta['text']}
                        update = (event.get('message') or {}).get('usage') or event.get('usage')
                        if isinstance(update, dict):
                            usage.update(update)
                            yield {'kind': 'usage', 'usage': dict(usage)}
                        completed = completed or kind == 'message_stop'
                    elif protocol == 'openai-responses':
                        if kind == 'response.output_text.delta':
                            yield {'kind': 'text', 'text': event['delta']}
                        if kind == 'response.completed':
                            completed = True
                            usage = event.get('response', {}).get('usage')
                            if usage is not None:
                                yield {'kind': 'usage', 'usage': usage}
                    elif protocol == 'google-generative-ai':
                        for candidate in event.get('candidates', []):
                            for part in candidate.get('content', {}).get('parts', []):
                                if isinstance(part.get('text'), str) and not part.get('thought'):
                                    yield {'kind': 'text', 'text': part['text']}
                            completed = completed or candidate.get('finishReason') not in (None, 'FINISH_REASON_UNSPECIFIED')
                        if event.get('usageMetadata') is not None:
                            yield {'kind': 'usage', 'usage': event['usageMetadata']}
                    elif protocol == 'google-interactions':
                        delta = event.get('delta', {})
                        if kind in ('step.delta', 'content.delta') and delta.get('type') == 'text':
                            yield {'kind': 'text', 'text': delta.get('text', '')}
                        if kind in ('interaction.completed', 'interaction.complete'):
                            interaction = event.get('interaction', {})
                            if interaction.get('status') in (None, 'completed'):
                                completed = True
                            if interaction.get('usage') is not None:
                                yield {'kind': 'usage', 'usage': interaction['usage']}
                    name = ''
            if active.cancelled.is_set():
                raise ModelError(409, 'cancelled', '模型请求已取消')
            if not completed:
                raise ModelError(502, 'stream_interrupted', '模型流未返回完成事件')
            yield {'kind': 'done'}
        finally:
            client.close()
            self.finish(request_id, active)
