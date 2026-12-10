#!/usr/bin/env python3
"""One isolated OpenCode turn over the caller-owned Natsum relay."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from kernel_endpoint import kernel_endpoint

DEPS = ROOT / 'runtime/deps/opencode'
BINARY = DEPS / 'opencode'
SANDBOX = '/usr/bin/sandbox-exec'


def emit(kind, **fields):
    print(json.dumps({'kind': kind, **fields}, ensure_ascii=False), flush=True)


def user_text(payload):
    messages = payload.get('messages')
    if not isinstance(messages, list):
        raise ValueError('messages must be an array')
    message = next((m for m in reversed(messages) if isinstance(m, dict) and m.get('role') == 'user'), None)
    content = message.get('content') if message else None
    if isinstance(content, list) and all(isinstance(c, dict) and c.get('type') in ('text', 'input_text') and isinstance(c.get('text'), str) for c in content):
        content = ''.join(c['text'] for c in content)
    if not isinstance(content, str) or not content.strip() or '\0' in content:
        raise ValueError('a nonempty text-only user message is required')
    return content


def run(payload):
    if not isinstance(payload, dict):
        raise ValueError('request must be an object')
    model = payload.get('model')
    if not isinstance(model, str) or not model or len(model) > 512 or '#' in model or any(ord(c) < 32 for c in model):
        raise ValueError('invalid model')
    prompt = user_text(payload)
    base = os.environ.get('NATSUM_OPENAI_BASE_URL', '')
    key = os.environ.get('NATSUM_OPENAI_API_KEY', '')
    url = urlsplit(base)
    if url.scheme != 'http' or url.hostname != '127.0.0.1' or not url.port or url.path != '/v1' or url.query or url.fragment or url.username or url.password:
        raise ValueError('relay URL must be http://127.0.0.1:PORT/v1')
    if not key or not BINARY.is_file() or (sys.platform == 'darwin' and not Path(SANDBOX).is_file()):
        raise ValueError('relay key, independent binary, and macOS sandbox are required')
    effort = payload.get('reasoning_effort', 'high')
    if effort not in ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
        raise ValueError('unsupported reasoning_effort')
    limits = payload.get('limits', {})
    if not isinstance(limits, dict):
        raise ValueError('invalid limits')
    maximum = payload.get('max_tokens', limits.get('maxOutputTokens'))
    context = limits.get('contextWindow')
    if maximum is not None and (type(maximum) is not int or not 1 <= maximum <= 1000000):
        raise ValueError('invalid max_tokens')
    if context is not None and (type(context) is not int or not 1 <= context <= 10000000):
        raise ValueError('invalid context window')
    body = {'reasoning_effort': effort}
    if maximum is not None:
        body['max_tokens'] = maximum
    if isinstance(payload.get('stream_options'), dict):
        body['stream_options'] = payload['stream_options']
    endpoint = kernel_endpoint()
    denied = ['tool.use', 'mcp.use', 'skill.use', 'plugin.use', 'websearch.use', 'integration.connect', 'experimental.server.pair']
    policies = [{'action': 'provider.use', 'resource': '*', 'effect': 'deny'},
                {'action': 'provider.use', 'resource': 'natsum', 'effect': 'allow'}]
    policies += [{'action': action, 'resource': '*', 'effect': 'deny'} for action in denied]
    permissions = [{'action': '*', 'resource': '*', 'effect': 'deny'}]
    if endpoint:
        # OpenCode matches managed tool.use against "<action>:<resource>".
        policies.extend([{'action': 'mcp.use', 'resource': 'natsum', 'effect': 'allow'},
                         {'action': 'tool.use', 'resource': 'natsum_*:*', 'effect': 'allow'}])
        permissions.append({'action': 'natsum_*', 'resource': '*', 'effect': 'allow'})
    model_config = {'name': model, 'capabilities': {'tools': bool(endpoint)}, 'body': body}
    model_limits = {}
    if maximum is not None:
        model_limits['output'] = maximum
    if context is not None:
        model_limits['context'] = context
    if model_limits:
        model_config['limit'] = model_limits
    config = {'update': 'disable', 'share': 'disabled', 'automations': False,
              'snapshots': False, 'compaction': {'auto': False, 'background': False}, 'policies': policies,
              'permissions': permissions,
              'providers': {'natsum': {'name': 'Natsum', 'env': ['NATSUM_OPENAI_API_KEY'],
                            'package': '@opencode/ai/providers/openai-compatible',
                            'settings': {'baseURL': base}, 'models': {model: model_config}}}}
    if endpoint:
        config['mcp'] = {'servers': {'natsum': {'type': 'remote', 'url': endpoint,
                         'oauth': False, 'codemode': False, 'protocol': 'legacy',
                         'timeout': {'startup': 12000, 'execution': 180000}}}}
    with tempfile.TemporaryDirectory(prefix='task-', dir=DEPS) as tmp:
        home, work = Path(tmp) / 'home', Path(tmp) / 'work'
        home.mkdir()
        work.mkdir()
        env = {'HOME': str(home), 'XDG_CONFIG_HOME': str(home / 'config'),
               'XDG_DATA_HOME': str(home / 'data'), 'XDG_CACHE_HOME': str(home / 'cache'),
               'XDG_STATE_HOME': str(home / 'state'), 'TMPDIR': tmp, 'PATH': '/usr/bin:/bin',
               'NATSUM_OPENAI_API_KEY': key, 'OPENCODE_CONFIG_CONTENT': json.dumps(config),
               'OPENCODE_CONFIG_PROJECT_DISABLE': '1', 'OPENCODE_DISABLE_CLAUDE_CODE': '1',
               'OPENCODE_DISABLE_AUTOUPDATE': '1', 'OPENCODE_DISABLE_MODELS_FETCH': '1',
               'OPENCODE_DISABLE_FREE_MODELS': '1', 'OPENCODE_FILEWATCHER_DISABLE': '1',
               'NO_COLOR': '1'}
        # A private OpenCode server binds an ephemeral loopback port. External sockets are denied.
        profile = '(version 1)(allow default)(deny network-outbound)(allow network-outbound (remote ip "localhost:*"))'
        args = [str(BINARY), 'run', '--standalone', '--format', 'json',
                '--thinking', '--title', 'Natsum task', '--model', 'natsum/' + model]
        if sys.platform == 'darwin' and os.environ.get('NATSUM_PARENT_SANDBOX') != '1':
            args = [SANDBOX, '-p', profile, *args]
        proc = subprocess.Popen(args, cwd=work, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, encoding='utf-8', start_new_session=True)
        def terminate(signum, frame):
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
            raise SystemExit(128 + signum)
        previous = {s: signal.signal(s, terminate) for s in (signal.SIGTERM, signal.SIGINT)}
        completed = False
        failure = False
        try:
            proc.stdin.write(prompt)
            proc.stdin.close()
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(event, dict):
                    continue
                kind, part = event.get('type'), event.get('part')
                if kind in ('text', 'reasoning') and isinstance(part, dict) and isinstance(part.get('text'), str):
                    emit(kind, text=part['text'])
                elif kind == 'tool_use':
                    name = part.get('tool', '') if isinstance(part, dict) else ''
                    if not endpoint or not name.startswith('natsum_'):
                        raise ValueError('OpenCode attempted a prohibited tool call')
                elif kind == 'error':
                    failure = True
                elif kind == 'step_finish' and isinstance(part, dict):
                    completed = part.get('reason') in ('stop', 'end_turn')
                    tokens = part.get('tokens')
                    if isinstance(tokens, dict):
                        cache = tokens.get('cache') if isinstance(tokens.get('cache'), dict) else {}
                        if all(type(tokens.get(k)) is int for k in ('input', 'output', 'reasoning')) and all(type(cache.get(k)) is int for k in ('read', 'write')):
                            prompt_count = tokens['input'] + cache['read'] + cache['write']
                            completion_count = tokens['output'] + tokens['reasoning']
                            emit('usage', usage={'prompt_tokens': prompt_count, 'completion_tokens': completion_count,
                                                 'total_tokens': prompt_count + completion_count})
            code = proc.wait()
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGTERM)
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    os.killpg(proc.pid, signal.SIGKILL)
                    proc.wait()
            if proc.stdout:
                proc.stdout.close()
            for sig, old in previous.items():
                signal.signal(sig, old)
        if code or failure or not completed:
            raise ValueError('OpenCode did not complete the turn')
        emit('done')


def main():
    if sys.argv[1:] == ['--help']:
        print('Natsum OpenCode bridge: read one OpenAI chat payload from stdin; emit JSONL events.')
        return 0
    if sys.argv[1:] == ['--version']:
        print('natsum-opencode bridge 0.1.0 (OpenCode 2.4.6)')
        return 0
    try:
        line = sys.stdin.buffer.readline(8 * 1024 * 1024 + 1)
        if not line or len(line) > 8 * 1024 * 1024:
            raise ValueError('missing or oversized request')
        run(json.loads(line))
        return 0
    except (ValueError, OSError, UnicodeError, json.JSONDecodeError) as exc:
        emit('error', message=str(exc))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
