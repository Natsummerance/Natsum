"""Conversation-scoped, cached voice generation using the native wallet."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from uuid import uuid4
import wave

import httpx
from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse

from .core import CoreError, unpack
from .member_storage import require_storage
from .providers_api import speech_enabled
from .speech_config import ANIME_CHILD, ANIME_VOICES, DEFAULT, LANGUAGES, MODELS, VOICES, plan, preferences, spoken_text
from .storage import stamp

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))
from configs.capability_memory import available_memory

MODELS_PATH = Path(os.environ.get('DEEKSUCK_SPEECH_MODELS', str(Path.home() / 'AI/models/speech/tts'))).expanduser()


def clip_path(store, owner, conversation, clip):
    directory = store.files.root / str(int(owner)) / 'tts' / 'works' / conversation
    path = directory / (clip + '.wav')
    if path.resolve() != path:
        raise ValueError('unsafe_content_file')
    return path


def public_clip(row):
    return {'id': row['id'], 'name': '朗读 · ' + VOICES[row['voice']].split(' · ')[0], 'mime': 'audio/wav',
            'url': f'/api/conversations/{row["conversation_id"]}/speech/{row["id"]}/audio',
            'duration_seconds': row['milliseconds'] / 1000, 'credits': row['quota'] / 1000}


def conversation_clips(store, ident, owner):
    with store.db() as db:
        rows = db.execute("SELECT * FROM conversation_speech WHERE conversation_id=? AND user_id=? AND status='ready' ORDER BY created_at",
                          (ident, int(owner))).fetchall()
    return [public_clip(row) for row in rows]


def synthesize(model, settings, destination):
    _, folder, _, _ = MODELS[model]
    worker = ROOT / 'configs/deeksuck/chat_speech_worker.py'
    python = ROOT / 'vendor/mlx-audio/.venv/bin/python'
    if not (MODELS_PATH / folder / 'config.json').is_file():
        raise CoreError('所选朗读模型暂不可用', 503, 'speech_model_unavailable')
    try:
        if available_memory() < 10 * 1024**3:
            raise CoreError('本机可用内存不足 10 GiB，请稍后朗读', 503, 'speech_memory_low')
        env = dict(os.environ, PYTHONPATH=str(ROOT / 'vendor/mlx-audio'), HF_HUB_OFFLINE='1',
                   HF_DATASETS_OFFLINE='1', TRANSFORMERS_OFFLINE='1', PYTHONDONTWRITEBYTECODE='1')
        result = subprocess.run([str(python), '-B', str(worker), str(MODELS_PATH / folder), str(destination)],
            input=json.dumps({**settings, 'model': model}, ensure_ascii=False), text=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=ROOT, env=env, timeout=240)
    except (OSError, RuntimeError, subprocess.SubprocessError):
        raise CoreError('朗读服务暂时不可用，请稍后重试', 503, 'speech_worker_unavailable') from None
    if result.returncode or not destination.is_file():
        raise CoreError('语音未完整生成，请重试', 502, 'speech_generation_failed')
    if settings['voice'] == ANIME_CHILD:
        apply_child_voice(destination)


def apply_child_voice(path):
    """Apply the approved preview's pitch, resonance and duration treatment."""
    try:
        with wave.open(str(path), 'rb') as wav:
            rate = wav.getframerate()
            duration = wav.getnframes() / rate
        raised = round(rate * 2 ** (2.25 / 12))
        filters = (f'asetrate={raised},aresample={rate},atempo={rate / raised:.8f},'
                   'equalizer=f=360:t=q:w=0.9:g=-1.7,equalizer=f=3000:t=q:w=0.9:g=0.8,'
                   f'apad,atrim=duration={duration:.6f},afade=t=out:st={max(0, duration - .04):.6f}:d=0.04')
        with tempfile.TemporaryDirectory(prefix='child-voice-', dir=path.parent) as directory:
            rendered = Path(directory) / 'processed.wav'
            subprocess.run(['/opt/homebrew/bin/ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin',
                            '-i', str(path), '-af', filters, '-c:a', 'pcm_s16le', str(rendered)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=60)
            rendered.replace(path)
    except (OSError, EOFError, wave.Error, subprocess.SubprocessError):
        raise CoreError('童声音色处理未完成，请重试', 502, 'speech_child_voice_processing_failed') from None


def duration_ms(path):
    try:
        with wave.open(str(path), 'rb') as wav:
            frames, rate = wav.getnframes(), wav.getframerate()
    except (wave.Error, EOFError, OSError):
        raise CoreError('语音文件无法读取', 502, 'invalid_speech_audio') from None
    duration = (frames * 1000 + rate - 1) // rate
    if not 0 < duration <= 600000:
        raise CoreError('朗读成品超过单条语音时长限制', 422, 'speech_duration_outside_limit')
    return duration


async def charge(gateway, ident, owner, model, duration):
    try:
        key = (gateway.state / 'secrets/model-sync-secret').read_text().strip()
        response = await gateway.core.client.post('/internal/deeksuck/speech-charge',
            headers={'Authorization': 'Bearer ' + key, 'Cookie': ''},
            json={'clip_id': ident, 'user_id': owner, 'voice_model': model, 'milliseconds': duration})
        value = unpack(response)
        if not isinstance(value, dict) or value.get('clip_id') != ident or type(value.get('quota')) is not int:
            raise ValueError()
        return value['quota']
    except CoreError as error:
        if error.code == 'insufficient_credits':
            raise CoreError('Credits 不足，补足后可直接播放已生成的语音', 402, 'insufficient_credits') from None
    except (ValueError, OSError, httpx.HTTPError):
        pass
    raise CoreError('语音扣费结果待核对，重试只核对原记录', 503, 'speech_charge_unconfirmed')


def register_chat_speech(app, gateway):
    from .conversations import identifier, own
    from .server import body
    gateway.speech_tasks = set()
    gateway.speech_busy = set()
    speech_worker = asyncio.Lock()
    active_requests = set()
    store = gateway.store

    def website_style(value):
        if not isinstance(value, dict):
            raise CoreError('朗读设置格式不正确', 422, 'invalid_speech_preferences')
        return preferences({**value, 'model': 'expressive'})

    def options(owner):
        saved = gateway.store.setting('speech:' + str(owner), {})
        name, _, quota, _ = MODELS['expressive']
        return {'current': website_style(saved.get('current', {})),
                'presets': [{**row, 'style': website_style(row['style'])} for row in saved.get('presets', [])],
                'enabled': speech_enabled(gateway),
                'models': [{'id': 'expressive', 'name': name, 'credits_per_second': quota / 1000,
                            'emotion_supported': True}],
                'voices': VOICES, 'voices_require_expression': list(ANIME_VOICES), 'languages': LANGUAGES}

    @app.get('/api/chat/speech/options')
    async def get_options(request: Request):
        _session, user = await gateway.member(request)
        return options(user['id'])

    @app.put('/api/chat/speech/options')
    async def set_options(request: Request):
        _session, user = await gateway.member(request)
        data = await body(request)
        if set(data) != {'current', 'presets'} or not isinstance(data['presets'], list) or len(data['presets']) > 8:
            raise CoreError('最多可保存 8 个朗读预设', 422, 'invalid_speech_presets')
        presets = []
        for row in data['presets']:
            if (not isinstance(row, dict) or set(row) != {'name', 'style'} or not isinstance(row['name'], str)
                    or not 1 <= len(row['name'].strip()) <= 32 or any(item['name'] == row['name'].strip() for item in presets)):
                raise CoreError('预设名称须唯一，长度为 1–32 字', 422, 'invalid_speech_presets')
            presets.append({'name': row['name'].strip(), 'style': website_style(row['style'])})
        key = 'speech:' + str(user['id'])
        value = {'current': website_style(data['current']), 'presets': presets}
        previous = gateway.store.setting(key, {})
        growth = len(json.dumps(value, ensure_ascii=False).encode()) - (len(json.dumps(previous, ensure_ascii=False).encode()) if previous else 0)
        require_storage(gateway.store, user['id'], growth)
        gateway.store.set_setting(key, value)
        return options(user['id'])

    async def generate(conversation, owner, quota_available, ident, model, settings):
        path = clip_path(store, owner, conversation, ident)
        if not path.is_file():
            if quota_available <= 0:
                raise CoreError('Credits 不足', 402, 'insufficient_credits')
            require_storage(store, owner)
            with tempfile.TemporaryDirectory(prefix='chat-speech-', dir=gateway.state) as temp:
                stage = Path(temp) / 'clip.wav'
                async with speech_worker:
                    await asyncio.to_thread(synthesize, model, settings, stage)
                duration_ms(stage)
                require_storage(store, owner, stage.stat().st_size)
                store.files.directory(owner, 'tts', 'works')
                path.parent.mkdir(mode=0o700, exist_ok=True)
                stage.chmod(0o600)
                stage.replace(path)
        duration = duration_ms(path)
        quota = await charge(gateway, ident, owner, model, duration)
        with store.db() as db:
            db.execute("UPDATE conversation_speech SET status='ready',milliseconds=?,quota=? WHERE id=?", (duration, quota, ident))
            row = db.execute('SELECT * FROM conversation_speech WHERE id=?', (ident,)).fetchone()
        return public_clip(row) | {'cached': False}

    def request_state(ident, owner, request_id, index=None):
        with store.db() as db:
            row = db.execute('''SELECT c.*, r.message_index, r.cached, r.error_code, r.error_message
                FROM conversation_speech_requests r JOIN conversation_speech c
                    ON c.id=r.clip_id AND c.conversation_id=r.conversation_id AND c.user_id=r.user_id
                WHERE r.id=? AND r.conversation_id=? AND r.user_id=?''', (request_id, ident, owner)).fetchone()
        if row is None:
            return None
        if index is not None and row['message_index'] != index:
            raise CoreError('此朗读编号已关联其他回复', 409, 'speech_request_conflict')
        if row['status'] == 'ready':
            if clip_path(store, owner, ident, row['id']).is_file():
                return {'status': 'ready', 'clip': public_clip(row) | {'cached': bool(row['cached'])}}
            return {'status': 'failed', 'error': {'code': 'speech_file_missing', 'message': '已生成的语音文件缺失'}}
        if row['error_code']:
            return {'status': 'failed', 'error': {'code': row['error_code'], 'message': row['error_message']}}
        if request_id in active_requests:
            return {'status': 'pending'}
        return {'status': 'failed', 'error': {'code': 'speech_interrupted', 'message': '朗读任务已中断，未找到可播放的语音'}}

    @app.get('/api/conversations/{ident}/speech/requests/{request_id}')
    async def speech_status(ident: str, request_id: str, request: Request):
        _session, user = await gateway.member(request)
        state = request_state(identifier(ident), int(user['id']), identifier(request_id))
        if state is None:
            raise CoreError('未找到这次朗读', 404, 'speech_request_not_found')
        return state

    @app.post('/api/conversations/{ident}/speech')
    async def create_clip(ident: str, request: Request):
        _session, user = await gateway.member(request)
        owner = int(user['id'])
        ident = identifier(ident)
        data = await body(request)
        index = data.get('message_index')
        if set(data) - {'message_index', 'request_id'} or type(index) is not int or index < 0:
            raise CoreError('请选择已完成的回复', 422, 'invalid_speech_message')
        request_id = identifier(data['request_id']) if 'request_id' in data else None
        if request_id:
            state = request_state(ident, owner, request_id, index)
            if state is not None:
                return JSONResponse(state, status_code=202 if state['status'] == 'pending' else 200)
            with store.db() as db:
                if db.execute('SELECT 1 FROM conversation_speech_requests WHERE id=?', (request_id,)).fetchone():
                    raise CoreError('未找到这次朗读', 404, 'speech_request_not_found')
        conversation = own(gateway, ident, owner)
        messages = conversation['messages']
        if index >= len(messages) or messages[index].get('role') != 'assistant':
            raise CoreError('请选择已完成的回复', 422, 'invalid_speech_message')
        return await prepare(ident, owner, user.get('quota', 0), spoken_text(messages[index].get('content')),
                             index=index, request_id=request_id)

    async def prepare(ident, owner, quota_available, text, *, index=None, request_id=None):
        if not isinstance(text, str) or not text.strip() or len(text) > 6000:
            raise CoreError('单次语音支持 1–6000 字', 422, 'speech_text_outside_limit')
        if ident in gateway.speech_busy:
            raise CoreError('此对话已有朗读正在处理', 409, 'speech_busy')
        persona = gateway.personas.for_conversation(owner, ident) or {}
        if persona.get('id'):
            try:
                persona = gateway.personas.get(owner, persona['id'])
            except CoreError as error:
                if error.code != 'persona_not_found':
                    raise
        style = website_style(persona.get('speech') or options(owner)['current'])
        settings = plan(text, style)
        model = style['model']
        fingerprint = hashlib.sha256(json.dumps([model, settings], sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        with store.db() as db:
            row = db.execute('SELECT * FROM conversation_speech WHERE conversation_id=? AND fingerprint=?',
                             (ident, fingerprint)).fetchone()
            cached = row is not None and row['status'] == 'ready'
            if not cached and not speech_enabled(gateway):
                raise CoreError('管理员已关闭语音生成', 403, 'speech_disabled')
            if row is None:
                if quota_available <= 0:
                    raise CoreError('Credits 不足', 402, 'insufficient_credits')
                clip = str(uuid4())
                db.execute("INSERT INTO conversation_speech VALUES (?,?,?,?,?,?,'pending',NULL,NULL,?)",
                           (clip, ident, owner, fingerprint, model, settings['voice'], stamp()))
            else:
                clip = row['id']
            if request_id:
                db.execute('''INSERT INTO conversation_speech_requests (id,conversation_id,user_id,message_index,clip_id,cached)
                    VALUES (?,?,?,?,?,?)''', (request_id, ident, owner, index, clip, cached))
        if cached:
            if request_id:
                return request_state(ident, owner, request_id)
            if not clip_path(store, owner, ident, clip).is_file():
                raise CoreError('已生成的语音文件缺失', 404, 'speech_file_missing')
            return public_clip(row) | {'cached': True}

        async def run():
            try:
                return await generate(ident, owner, quota_available, clip, model, settings)
            except Exception as error:
                if request_id:
                    detail = error if isinstance(error, CoreError) else CoreError('朗读暂时无法完成', 500, 'speech_failed')
                    with store.db() as db:
                        db.execute('UPDATE conversation_speech_requests SET error_code=?,error_message=? WHERE id=?',
                                   (detail.code, detail.message, request_id))
                raise

        gateway.speech_busy.add(ident)
        if request_id:
            active_requests.add(request_id)
        task = asyncio.create_task(run())
        gateway.speech_tasks.add(task)
        def done(value):
            gateway.speech_busy.discard(ident)
            active_requests.discard(request_id)
            gateway.speech_tasks.discard(value)
            if not value.cancelled():
                value.exception()
        task.add_done_callback(done)
        if request_id:
            return JSONResponse({'status': 'pending'}, status_code=202)
        return await asyncio.shield(task)

    gateway.speak_for_chat = prepare

    @app.api_route('/api/conversations/{ident}/speech/{clip}/audio', methods=['GET', 'HEAD'])
    async def audio(ident: str, clip: str, request: Request):
        _session, user = await gateway.member(request)
        with gateway.store.db() as db:
            row = db.execute("SELECT * FROM conversation_speech WHERE id=? AND conversation_id=? AND status='ready'",
                             (identifier(clip), identifier(ident))).fetchone()
        if not row or (int(user['id']) != row['user_id'] and int(user.get('role', 1)) < 10):
            raise CoreError('语音不存在', 404, 'speech_not_found')
        path = clip_path(gateway.store, row['user_id'], row['conversation_id'], row['id'])
        if not path.is_file():
            raise CoreError('语音不存在', 404, 'speech_not_found')
        return FileResponse(path, media_type='audio/wav')
