"""Translate private provider schemas into concise Chinese member controls."""
LABELS = {
    'caption': '曲风描述', 'lyrics': '歌词', 'duration': '时长（秒）', 'steps': '生成步数', 'seed': '随机种子',
    'prompt': '描述', 'negative_prompt': '排除内容', 'width': '宽度', 'height': '高度', 'length': '视频帧数',
    'frames': '视频帧数', 'fps': '帧率', 'input': '朗读文本', 'speed': '语速', 'temperature': '表现力',
    'instruct': '声音描述', 'reference_audio_id': '参考声音', 'reference_text': '参考音频原文',
    'reference_image_ids': '参考图片', 'first_frame_id': '首帧', 'last_frame_id': '尾帧',
    'audio_asset_id': '待识别音频', 'language': '语言', 'content_type': '音频格式',
}
DESCRIPTIONS = {
    'caption': '描述曲风、人声、乐器和编曲；歌词请填到歌词栏。',
    'lyrics': '用 [Verse]、[Chorus] 标记段落；纯音乐可填 [Instrumental]。',
    'steps': '步数影响耗时；先使用已配置的质量默认值。',
    'seed': '相同模型、参数和种子便于比较；不同后端结果可能有差异。',
    'reference_audio_id': '上传你有权使用的参考声音，并填写对应原文。',
    'reference_text': '准确填写参考音频中说出的文字。',
    'first_frame_id': '这张图片作为视频开头；首尾帧与多图参考模式分开使用。',
    'reference_image_ids': '提供人物或风格参考，最多四张。',
    'prompt': '写清主体、动作、场景和画面风格。',
    'audio_asset_id': '上传音频后提交识别，内容只关联当前成员。',
}
REASONS = {'owner_disabled': '管理员尚未开放', 'backend_offline': '本机后端未启动',
           'verified_local_model_unavailable': '所需权重尚不可用',
           'gradio_contract_and_memory_ownership_not_integrated': '此音乐路线仍在适配',
           'music_branch_contract_still_changing': '此音乐路线仍在适配'}


def resolved_schema(value):
    variants = value.get('anyOf')
    if variants:
        inner = next((v for v in variants if v.get('type') != 'null'), {})
        return {**inner, **{k: v for k, v in value.items() if k != 'anyOf'}}
    return value


def workflow_fields(schema):
    fields = []
    required = set(schema.get('required', []))
    for name, original in schema.get('properties', {}).items():
        if name in {'audio_base64', 'content_type'}:
            continue
        spec = resolved_schema(original)
        display_name = 'audio_upload_id' if name == 'audio_asset_id' else name
        file_field = name.endswith(('_asset_id', '_audio_id', '_frame_id')) or name == 'reference_image_ids'
        kind = ('file' if file_field else 'select' if 'enum' in spec else
                'number' if spec.get('type') in {'integer', 'number'} else
                'textarea' if name in {'caption', 'lyrics', 'prompt', 'input', 'reference_text', 'negative_prompt'} else 'text')
        value = {'name': display_name, 'label': LABELS.get(name, spec.get('title', name)), 'type': kind,
                 'required': name in required or name == 'audio_asset_id',
                 'description': DESCRIPTIONS.get(name, '')}
        for source, target in [('default', 'default'), ('minimum', 'min'), ('maximum', 'max'),
                               ('maxLength', 'maxLength')]:
            if source in spec:
                value[target] = spec[source]
        if kind == 'select':
            value['options'] = [{'value': x, 'label': str(x)} for x in spec['enum']]
        if kind == 'number':
            value['step'] = 1 if spec.get('type') == 'integer' else 0.1
        if file_field:
            value['accept'] = 'audio/*' if 'audio' in name else 'image/*'
            value['multiple'] = name == 'reference_image_ids'
        fields.append(value)
    return fields


async def console_providers(gateway):
    from .model_catalog import pricing_by_id
    from .media_plugin import media_model_id
    result = await gateway.adapter_call('GET', '/internal/providers')
    rows = result.get('providers', result.get('items', []))
    prices = pricing_by_id(gateway)

    def workflow(provider, ident, schema):
        model_id = media_model_id(provider, ident)
        price = prices.get(model_id, {})
        return {'id': ident, 'name': ident, 'fields': workflow_fields(schema), 'model_id': model_id,
                'pricing': {key: price[key] for key in ('configured', 'credits_per_unit', 'unit') if key in price}}

    return {'items': [{'id': p['id'], 'name': p.get('title', p['id']), 'type': p.get('kind'),
        'enabled': bool(p.get('enabled')), 'supported': bool(p.get('supported')),
        'available': bool(p.get('enabled') and p.get('supported') and p.get('state') in {'ready', 'online', 'busy'}),
        'status': p.get('state', 'unknown'), 'message': REASONS.get(p.get('reason'),
            '本机路线暂未就绪' if p.get('reason') else ''),
        'workflows': [workflow(p['id'], ident, schema) for ident, schema in p.get('workflows', {}).items()]}
        for p in rows]}


SPEECH_PROVIDER = 'qwen-tts-1.7b'
CHAT_PROVIDERS = {'comfy-image': 'Qwen Image 2.1 Omni · 图像',
                  'ace': 'ACE-Step 1.5 XL-SFT · 音乐',
                  'comfy-video': 'LTX 2.5 REDGraft · 视频'}


def speech_enabled(gateway):
    return gateway.store.setting('chat_speech_enabled', True) is True


async def chat_providers(gateway, *, admin=False):
    from adapter.providers import CHAT_MEDIA_WORKFLOWS
    from .media_plugin import media_model_id
    from .model_catalog import pricing_by_id
    from .speech_config import MODELS

    prices = pricing_by_id(gateway)
    result = await gateway.adapter_call('GET', '/internal/providers')
    rows = []
    for provider in result.get('providers', []):
        ident = provider['id']
        if ident not in CHAT_PROVIDERS:
            continue
        enabled = provider.get('chat_enabled') is True
        backend = provider.get('backend_state', 'unknown')
        workflows = []
        for name in provider.get('workflows', {}):
            if (ident, name) not in CHAT_MEDIA_WORKFLOWS:
                continue
            model = media_model_id(ident, name)
            price = prices.get(model, {})
            if admin or price.get('configured') and price.get('enabled') is not False:
                workflows.append({'id': name, 'model_id': model,
                                  'pricing': {key: price[key] for key in ('configured', 'credits_per_unit', 'unit')
                                              if key in price}})
        rows.append({'id': ident, 'name': CHAT_PROVIDERS[ident], 'type': provider['kind'],
                     'enabled': enabled, 'supported': provider.get('supported') is True,
                     'available': enabled and backend in {'ready', 'online', 'busy'} and bool(workflows),
                     'status': backend if enabled else 'owner-disabled', 'workflows': workflows})
    from .chat_speech import MODELS_PATH
    name, folder, quota, _ = MODELS['expressive']
    ready = (MODELS_PATH / folder / 'config.json').is_file()
    enabled = speech_enabled(gateway)
    rows.append({'id': SPEECH_PROVIDER, 'name': name, 'type': 'tts', 'enabled': enabled,
                 'supported': ready, 'available': enabled and ready,
                 'status': ('ready' if ready else 'backend-offline') if enabled else 'owner-disabled',
                 'workflows': [{'id': 'chat.speech', 'model_id': SPEECH_PROVIDER,
                                'pricing': {'configured': True, 'credits_per_unit': quota / 1000, 'unit': 'second'}}]})
    return {'items': rows if admin else [row for row in rows if row['available']]}
