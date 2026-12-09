"""Fixed local voice routes and member-selectable speech styles."""
import re

from .core import CoreError

MODELS = {
    'expressive': ('Qwen 1.7B · 强表现力', 'tts-qwen17-custom', 10, 10),
    'fast': ('Qwen 0.6B · 轻量', 'tts-qwen06-custom', 10, 8),
    'studio': ('Qwen 1.7B · 音色设计', 'tts-qwen17-design', 100, 10),
}
ANIME_SOFT = 'anime-soft'
ANIME_CHILD = 'anime-soft-child'
ANIME_VOICES = (ANIME_SOFT, ANIME_CHILD)
ANIME_SOFT_STYLE = (
    'A soft, bright adult female anime voice with a light upper-register resonance, clear diction, '
    'a gentle smiling tone, and slightly airy phrase endings. Keep the timbre soft across languages '
    'and follow the separate emotional direction and intensity.'
)
VOICES = {'auto': '按语言推荐', ANIME_CHILD: '海盐萌音 · 软萌童声', ANIME_SOFT: '海盐萌音 · 轻柔二次元',
          'vivian': 'Vivian · 明亮', 'serena': 'Serena · 温柔',
          'uncle_fu': 'Uncle Fu · 沉稳', 'dylan': 'Dylan · 北京', 'eric': 'Eric · 四川',
          'ryan': 'Ryan · 英语', 'aiden': 'Aiden · 英语', 'ono_anna': 'Ono Anna · 日语', 'sohee': 'Sohee · 韩语'}
LANGUAGES = {'auto': '自动识别／混读', 'chinese': '中文', 'english': '英语', 'japanese': '日语', 'korean': '韩语',
             'german': '德语', 'french': '法语', 'russian': '俄语', 'portuguese': '葡萄牙语',
             'spanish': '西班牙语', 'italian': '意大利语'}
DEFAULT = {'model': 'expressive', 'voice': 'auto', 'language': 'auto', 'emotion': '', 'intensity': 100}
VOICE_DESIGN = {'vivian': '明亮灵动的成年女声', 'serena': '温柔清澈的成年女声', 'uncle_fu': '低沉温暖的成年男声',
                'dylan': '自然亲切的成年北京男声', 'eric': '明快亲切的成年四川男声', 'ryan': '有活力的成年男声',
                'aiden': '清晰自然的成年男声', 'ono_anna': '轻快清亮的成年女声', 'sohee': '温暖开朗的成年女声',
                ANIME_SOFT: ANIME_SOFT_STYLE, ANIME_CHILD: ANIME_SOFT_STYLE}


def preferences(value):
    if not isinstance(value, dict) or set(value) - DEFAULT.keys():
        raise CoreError('朗读设置格式不正确', 422, 'invalid_speech_preferences')
    result = DEFAULT | value
    for key, choices in (('model', MODELS), ('voice', VOICES), ('language', LANGUAGES)):
        if not isinstance(result[key], str) or result[key] not in choices:
            raise CoreError('请选择可用的朗读模型、音色和语言', 422, 'invalid_speech_preferences')
    if result['voice'] in ANIME_VOICES and result['model'] == 'fast':
        raise CoreError('海盐萌音适用于 1.7B 朗读模型', 422, 'speech_voice_requires_expression')
    if (type(result['intensity']) is not int or not 0 <= result['intensity'] <= 100
            or not isinstance(result['emotion'], str) or len(result['emotion']) > 500):
        raise CoreError('情绪强度须为 0–100，情绪指令最多 500 字', 422, 'invalid_speech_preferences')
    return result


def primary_language(text):
    if re.search(r'[\u3040-\u30ff]', text):
        return 'japanese'
    if re.search(r'[\uac00-\ud7af]', text):
        return 'korean'
    if re.search(r'[\u4e00-\u9fff]', text):
        return 'chinese'
    if re.search(r'[\u0400-\u04ff]', text):
        return 'russian'
    return 'english'


def spoken_text(content):
    if not isinstance(content, str):
        return ''
    text = re.sub(r'```[\s\S]*?```', '（代码片段）', content)
    text = re.sub(r'!?\[([^\]]+)\]\(https?://[^)]+\)', r'\1', text)
    text = re.sub(r'(?m)^\s{0,3}(?:#{1,6}|[-*]>?)\s+', '', text)
    return text.replace('**', '').replace('`', '').strip()


def plan(text, style):
    recommended = {'chinese': 'vivian', 'japanese': 'ono_anna', 'korean': 'sohee'}
    primary = primary_language(text) if style['language'] == 'auto' else style['language']
    voice = recommended.get(primary, 'ryan') if style['voice'] == 'auto' else style['voice']
    parts = []
    for paragraph in re.split(r'\n\s*\n', text):
        current = ''
        for sentence in re.split(r'(?<=[。！？!?；;])\s*|(?<=[.])\s+', paragraph):
            while len(sentence) > 240:
                split = max(sentence.rfind(' ', 130, 240), sentence.rfind('，', 130, 240)) + 1 or 240
                if current.strip():
                    parts.append(current.strip())
                    current = ''
                parts.append(sentence[:split].strip())
                sentence = sentence[split:]
            if len(current) + len(sentence) > 240:
                parts.append(current.strip())
                current = ''
            current = (current + ' ' + sentence).strip()
        if current:
            parts.append(current)
    style_text = {0: 'Calm and even, with minimal emotional variation.',
                  1: 'Subtle emotion with natural pacing.',
                  2: 'Expressive, with clear emphasis and varied pacing.',
                  3: 'Rich, strongly expressive delivery. Follow the emotional arc, vary pitch, stress important words, pause naturally, and sound like a real person.'}
    intensity = style['intensity']
    instruct = style_text[0 if intensity == 0 else 1 if intensity < 34 else 2 if intensity < 67 else 3]
    instruct += f' Emotional intensity: {intensity}/100.'
    if style['emotion'].strip():
        instruct += '\nSpeaker direction: ' + style['emotion'].strip()
    if style['model'] == 'studio':
        instruct = VOICE_DESIGN[voice] + '。' + instruct
    elif voice in ANIME_VOICES:
        instruct = ANIME_SOFT_STYLE + '\n' + instruct
    return {'voice': voice, 'parts': [p for p in parts if p], 'language': style['language'],
            'instruct': None if style['model'] == 'fast' else instruct,
            **({'speaker': 'serena'} if voice in ANIME_VOICES and style['model'] == 'expressive' else {})}
