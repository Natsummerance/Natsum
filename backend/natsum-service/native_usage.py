"""Observe reported counters without changing native model bytes or execution."""
import json
import math
from uuid import uuid4

COUNTERS = ('prompt_tokens', 'completion_tokens', 'total_tokens', 'cached_tokens',
            'cache_creation_input_tokens', 'reasoning_tokens', 'cost')


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def normalize(raw, path):
    result = {key: raw[key] for key in COUNTERS if number(raw.get(key))}
    aliases = {'prompt_tokens': ('input_tokens', 'promptTokenCount', 'total_input_tokens'),
        'completion_tokens': ('output_tokens', 'candidatesTokenCount', 'total_output_tokens'),
        'total_tokens': ('totalTokenCount',), 'cached_tokens': ('cache_read_input_tokens', 'cachedContentTokenCount', 'total_cached_tokens'),
        'reasoning_tokens': ('thoughtsTokenCount', 'total_thought_tokens')}
    for name, keys in aliases.items():
        if name not in result:
            found = next((raw[key] for key in keys if number(raw.get(key))), None)
            if found is not None: result[name] = found
    for key in ('prompt_tokens_details', 'input_tokens_details'):
        details = raw.get(key)
        if isinstance(details, dict) and number(details.get('cached_tokens')):
            result['cached_tokens'] = details['cached_tokens']
    for key in ('completion_tokens_details', 'output_tokens_details'):
        details = raw.get(key)
        if isinstance(details, dict) and number(details.get('reasoning_tokens')):
            result['reasoning_tokens'] = details['reasoning_tokens']
    if path == '/v1/messages' and number(raw.get('input_tokens')):
        result['prompt_tokens'] = raw['input_tokens'] + sum(raw.get(key, 0) for key in
            ('cache_read_input_tokens', 'cache_creation_input_tokens') if number(raw.get(key, 0)))
    # Google reports visible output and thoughts separately. Its total remains
    # authoritative, including any other provider-reported internal tokens.
    if ('promptTokenCount' in raw or 'total_input_tokens' in raw) and 'completion_tokens' in result:
        result['completion_tokens'] += result.get('reasoning_tokens', 0)
    if 'prompt_tokens' in result and 'completion_tokens' in result:
        result.setdefault('total_tokens', result['prompt_tokens'] + result['completion_tokens'])
    return result


class UsageObserver:
    """One ID per real HTTP inference call; SSE updates replace that call only."""
    def __init__(self, path, content_type, emit):
        self.path, self.emit = path, emit
        self.sse = 'text/event-stream' in content_type.lower()
        self.pending = b''
        self.lines = []
        self.raw = {}
        self.call_id = uuid4().hex
        self.failed = False
        self.dropping = False
        self.update({}, 'running')

    def update(self, usage, state='running'):
        self.emit({'kind':'usage', 'scope':'model-call', 'source':'model-relay',
            'callId':self.call_id, 'callState':state, 'usage':usage})

    def event(self, event):
        if not isinstance(event, dict): return
        if event.get('error') or event.get('type') in ('error', 'response.failed') or event.get('event_type') == 'interaction.failed':
            self.failed = True
        for obj in (event, event.get('message'), event.get('response'), event.get('interaction')):
            if not isinstance(obj, dict): continue
            usage = obj.get('usage') or obj.get('usageMetadata')
            if isinstance(usage, dict):
                self.raw.update(usage)
                self.update(normalize(self.raw, self.path))

    def data(self, data):
        if getattr(self, 'oversized', False): return
        self.pending += data
        if not self.sse:
            # Counter observation must never require buffering large model media.
            if len(self.pending) > 16*1024*1024: self.pending = b''; self.oversized = True
            return
        lines = self.pending.split(b'\n'); self.pending = lines.pop()
        for line in lines:
            line = line.rstrip(b'\r')
            if self.dropping:
                if not line: self.dropping = False
                continue
            if line.startswith(b'data:'):
                self.lines.append(line[5:].lstrip())
            elif not line:
                self.flush_event()
            if len(self.pending) + sum(map(len, self.lines)) > 4*1024*1024:
                self.lines.clear(); self.dropping = True
        if len(self.pending) > 4*1024*1024:
            self.pending = b''; self.lines.clear(); self.dropping = True

    def flush_event(self):
        value = b'\n'.join(self.lines); self.lines.clear()
        if value and value != b'[DONE]':
            try: self.event(json.loads(value))
            except (ValueError, TypeError): pass

    def finish(self, success, *, cancelled=False):
        if self.sse:
            if not self.dropping and self.pending.startswith(b'data:'): self.lines.append(self.pending[5:].lstrip())
            self.flush_event()
        elif not getattr(self, 'oversized', False):
            try: self.event(json.loads(self.pending))
            except (ValueError, TypeError): pass
        state = 'failed' if self.failed else 'cancelled' if cancelled else 'completed' if success else 'failed'
        self.update(normalize(self.raw, self.path), state)


def project_usage(row, frame):
    """Prefer observed HTTP calls; never add an SDK aggregate to those calls.

    A kernel may also settle one scope:'turn' aggregate for the request (DSH
    journal step counts and model/tool timings). Observed calls stay the sole
    source of token counters; the aggregate contributes only its non-counter
    facts, so steps and durations survive without double-counting tokens.
    """
    state = row.setdefault('_usage_state', {'relay':{}, 'native':{}})
    scope = frame.get('scope', 'unreported')
    source = 'relay' if frame.get('source') == 'model-relay' else 'native'
    raw = frame.get('usage')
    usage = {key:value for key,value in raw.items() if number(value)} if isinstance(raw, dict) else {}
    call_id = frame.get('callId')
    if scope == 'model-call' and isinstance(call_id, str):
        prior = state[source].get(call_id, {})
        state[source][call_id] = {'usage':{**prior.get('usage', {}), **usage},
            'callState':frame.get('callState', prior.get('callState'))}
    else:
        state['aggregate'] = {'usage':usage, 'scope':scope}
    calls = state['relay'] or state['native']
    if calls:
        reported = [item['usage'] for item in calls.values()]
        keys = set().union(*(item.keys() for item in reported))
        result = {key:sum(item.get(key, 0) for item in reported) for key in keys}
        result['modelRequestCount'] = len(calls)
        if state['relay'] and all(item.get('callState') in ('completed', 'failed', 'cancelled') for item in calls.values()):
            result['modelErrorCount'] = sum(item['callState'] == 'failed' for item in calls.values())
        incomplete = [key for key in COUNTERS if any(key not in item for item in reported)]
        diagnostics = {'source':'model-relay' if state['relay'] else 'native-sdk',
            'scope':'turn', 'incompleteCounters':incomplete, 'modelCalls':len(calls)}
        aggregate = state.get('aggregate')
        if isinstance(aggregate, dict) and aggregate.get('scope') == 'turn':
            for key, value in aggregate['usage'].items():
                if key not in COUNTERS:
                    result[key] = value
    else:
        aggregate = state.get('aggregate', {'usage':{}, 'scope':'unreported'})
        result = aggregate['usage'] if aggregate['scope'] == 'turn' else {}
        diagnostics = {'source':'native-sdk', 'scope':aggregate['scope'],
            'incompleteCounters':[key for key in COUNTERS if key not in result],
            **({'nativeUsage':aggregate['usage']} if aggregate['scope'] != 'turn' else {})}
    row['turn']['usage'] = result
    row['turn']['usageDiagnostics'] = diagnostics
