#!/usr/bin/env python3
"""One isolated Loop CLI turn; the caller owns the relay and OS sandbox."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend'))
from kernel_endpoint import kernel_endpoint

DEPS = ROOT / 'runtime/deps/loop'
LOOP = DEPS / ('loop-aarch64-apple-darwin/loop' if sys.platform == 'darwin' else 'loop-x86_64-unknown-linux-gnu/loop')
DENY = ('read', 'grep', 'glob', 'ls', 'write', 'edit', 'bash', 'web_fetch',
        'web_search', 'exit_plan', 'task', 'agent', 'skill', 'workflow', 'todo', 'subagent',
        'spawn_task', 'memory_read', 'memory_write', 'memory_list')


def emit(kind, **fields):
    print(json.dumps({'kind': kind, **fields}, ensure_ascii=False), flush=True)


def last_user_text(payload):
    messages = payload.get('messages')
    if not isinstance(messages, list):
        raise ValueError('messages must be an array')
    user = next((m for m in reversed(messages) if isinstance(m, dict) and m.get('role') == 'user'), None)
    if not user:
        raise ValueError('a user message is required')
    content = user.get('content')
    if isinstance(content, str):
        return content
    if isinstance(content, list) and all(isinstance(c, dict) and c.get('type') in ('text', 'input_text') and isinstance(c.get('text'), str) for c in content):
        return ''.join(c['text'] for c in content)
    raise ValueError('Loop bridge accepts text-only user messages')


def run(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get('model'), str) or not payload['model']:
        raise ValueError('a model is required')
    model = payload['model']
    user_text = last_user_text(payload)
    if not user_text:
        raise ValueError('empty user text is not supported')
    if '\0' in model or '\0' in user_text:
        raise ValueError('NUL characters are not supported')
    base = os.environ.get('NATSUM_OPENAI_BASE_URL', '')
    key = os.environ.get('NATSUM_OPENAI_API_KEY', '')
    url = urlsplit(base)
    if url.scheme != 'http' or url.hostname != '127.0.0.1' or not url.port or url.path != '/v1' or url.query or url.fragment or url.username or url.password:
        raise ValueError('relay URL must be http://127.0.0.1:PORT/v1')
    if not key:
        raise ValueError('relay API key is required')
    if not LOOP.is_file():
        raise ValueError('independent Loop binary is missing')
    effort = payload.get('reasoning_effort', 'high')
    if effort not in ('off', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'):
        raise ValueError('unsupported reasoning_effort')
    limits = payload.get('limits') or {}
    maximum = payload.get('max_tokens') or limits.get('maxOutputTokens', 65536)
    context = limits.get('contextWindow', 262144)
    if type(maximum) is not int or not (1 <= maximum <= 1000000):
        raise ValueError('max_tokens must be a positive integer')
    endpoint = kernel_endpoint()
    with tempfile.TemporaryDirectory(prefix='task-', dir=DEPS) as tmp:
        root = Path(tmp)
        home = root / 'home'
        cwd = root / 'work'
        agent = home / '.loop/agent'
        cwd.mkdir(parents=True)
        agent.mkdir(parents=True)
        settings = {'defaultThinkingLevel': effort, 'defaultProjectTrust': 'never',
                    'tracing': {'enabled': False}, 'compaction': {'enabled': False},
                    'providers': [{'id': 'natsum', 'name': 'Natsum relay', 'baseUrl': base}],
                    'toolPermissions': {name: 'deny' for name in DENY}}
        if endpoint:
            settings['mcpServers'] = {'natsum': {'url': endpoint}}
            settings['toolPermissions']['mcp__natsum__*'] = 'allow'
        provider = {'providers': [{'id': 'natsum', 'baseUrl': base,
                     'apiKeyEnv': ['NATSUM_OPENAI_API_KEY'],
                     'models': [{'id': model, 'reasoning': True,
                                 'contextWindow': context, 'maxTokens': maximum}]}]}
        (agent / 'settings.json').write_text(json.dumps(settings), encoding='utf-8')
        (agent / 'models.json').write_text(json.dumps(provider), encoding='utf-8')
        child_env = {'HOME': str(home), 'LOOP_CODING_AGENT_DIR': str(agent),
                     'NATSUM_OPENAI_API_KEY': key, 'PATH': '/usr/bin:/bin:/usr/sbin:/sbin',
                     'TMPDIR': str(root), 'NO_COLOR': '1'}
        args = [str(LOOP), '--cwd', str(cwd), '--provider', 'natsum', '--model', model,
                '--system-prompt=', '--no-context-files', '--no-web', '--permission-mode',
                'ask' if endpoint else 'read-only', '--output-format', 'stream-json', '--print=' + user_text]
        proc = subprocess.Popen(args, cwd=cwd, env=child_env, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, encoding='utf-8')
        result = None
        approved_ids = set()
        try:
            for line in proc.stdout:
                try:
                    event = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if not isinstance(event, dict):
                    continue
                if event.get('type') == 'result':
                    result = event
                    continue
                update = event.get('update')
                if not isinstance(update, dict):
                    continue
                kind = update.get('type')
                if kind in ('tool_call_preparing', 'tool_call', 'tool_call_update'):
                    name, call_id = update.get('name'), update.get('id')
                    if endpoint and isinstance(name, str) and name.startswith('mcp__natsum__'):
                        approved_ids.add(call_id)
                    elif name or not call_id or call_id not in approved_ids:
                        raise ValueError('Loop attempted a prohibited tool call')
                    continue
                content = update.get('content')
                if not isinstance(content, dict) or content.get('type') != 'text' or not isinstance(content.get('text'), str):
                    continue
                if kind == 'message_chunk' and update.get('role') == 'agent':
                    emit('text', text=content['text'])
                elif kind == 'thought_chunk':
                    emit('reasoning', text=content['text'])
            code = proc.wait()
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            if proc.stdout:
                proc.stdout.close()
        if code != 0 or not isinstance(result, dict) or result.get('error') or result.get('exit_code') != 0:
            raise ValueError('Loop did not complete the turn')
        if result.get('stop') != 'end_turn':
            raise ValueError('Loop ended without completing the turn: ' + str(result.get('stop')))
        usage = result.get('usage')
        if isinstance(usage, dict):
            converted = {}
            for source, target in (('input_tokens', 'prompt_tokens'),
                                   ('output_tokens', 'completion_tokens'),
                                   ('total_tokens', 'total_tokens')):
                if source in usage:
                    converted[target] = usage[source]
            if converted:
                emit('usage', usage=converted)
        emit('done')


def main():
    if sys.argv[1:] == ['--help']:
        print('Natsum Loop bridge: read one OpenAI chat payload from stdin; write JSONL events.')
        return 0
    if sys.argv[1:] == ['--version']:
        print('natsum-loop bridge 0.1.0 (Loop 0.7.1)')
        return 0
    try:
        line = sys.stdin.readline()
        if not line:
            raise ValueError('missing request')
        run(json.loads(line))
        return 0
    except (ValueError, OSError, json.JSONDecodeError) as exc:
        emit('error', message=str(exc))
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
