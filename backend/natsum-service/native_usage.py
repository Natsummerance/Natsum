"""Observe reported counters without changing native model bytes or execution."""
import json
import math
import time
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
        self.started = time.monotonic()
        self.started_at = time.time_ns()//1_000_000
        self.first_token_at = None
        self.tool_ids = {}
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
            'callId':self.call_id, 'callState':state, 'usage':usage,
            'startedAt':self.started_at, 'measuredAt':time.time_ns()//1_000_000,
            **({'firstTokenAt':self.first_token_at} if self.first_token_at is not None else {}),
            **({'toolCallIds':list(self.tool_ids)} if self.tool_ids else {}),
            'durationMs':round((time.monotonic()-self.started)*1000,3)})

    def _observe_output(self,event):
        # Keep only identifiers and the first observed model delta. Never store
        # response bodies, arguments, reasoning or request headers in statistics.
        def remember(item):
            if not isinstance(item,dict):return
            for key in ('id','call_id','callId'):
                ident=item.get(key)
                if isinstance(ident,str) and 0<len(ident)<=512 and len(self.tool_ids)<512:
                    self.tool_ids.setdefault(ident,None)
        def items(value):
            return value if isinstance(value,list) else ()
        def mapping(value):
            return value if isinstance(value,dict) else {}
        kind=event.get('type')
        delta=event.get('delta')
        produced=kind in ('response.output_text.delta','response.reasoning_text.delta',
                          'response.reasoning_summary_text.delta','response.function_call_arguments.delta') and bool(delta)
        if kind=='content_block_delta' and isinstance(delta,dict):
            produced=any(delta.get(k) for k in ('text','thinking','partial_json'))
        block=mapping(event.get('content_block'))
        if block.get('type') in ('tool_use','server_tool_use'):remember(block)
        for block in items(event.get('content')):
            if mapping(block).get('type') in ('tool_use','server_tool_use'):remember(block)
        response=mapping(event.get('response')) or event
        for item in (*items(response.get('output')),event.get('item')):
            if mapping(item).get('type') in ('function_call','custom_tool_call','local_shell_call','web_search_call'):
                remember(item)
        for choice in items(event.get('choices')):
            part=mapping(mapping(choice).get('delta')) or mapping(mapping(choice).get('message'))
            for call in items(part.get('tool_calls')):
                remember(call)
                if mapping(mapping(call).get('function')).get('arguments'):produced=True
            if any(part.get(k) for k in ('content','reasoning_content','reasoning')):produced=True
        for candidate in items(event.get('candidates')):
            for part in items(mapping(mapping(candidate).get('content')).get('parts')):
                if mapping(part).get('text'):produced=True
                if mapping(part).get('functionCall'):
                    remember(part['functionCall'])
                    produced=True
        if self.sse and self.first_token_at is None and produced:
            self.first_token_at=time.time_ns()//1_000_000

    def event(self, event):
        if not isinstance(event, dict): return
        self._observe_output(event)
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


def context_measurements(payload):
    """Only keep aggregate UTF-16 lengths and DSH estimates, never message or tool bodies."""
    weights, chars = [0,0,0], [0,0,0]
    def count(index, value):
        if not value:return
        text=value if isinstance(value,str) else json.dumps(value,ensure_ascii=False,separators=(',',':'))
        size=len(text.encode('utf-16-le',errors='replace'))//2
        chars[index]+=size
        weights[index]+=math.ceil(size/4)+4
    for key in ('system','instructions','systemInstruction','system_instruction'):
        count(0,payload.get(key))
    count(1,payload.get('tools') or payload.get('functions'))
    messages=payload.get('messages') or payload.get('input') or payload.get('contents') or []
    for part in messages if isinstance(messages,list) else [messages]:
        if isinstance(part,dict) and part.get('role') in ('system','developer'):
            count(0,part.get('content'))
        else:count(2,part)
    return weights, chars


def context_weights(payload):
    return context_measurements(payload)[0]


def model_observation(row, frame):
    """Translate a single settled relay call to Gloom events. Replay uses its original revision."""
    if frame.get('source')!='model-relay' or frame.get('scope')!='model-call':return None
    if frame.get('callState') not in ('completed','failed','cancelled'):return None
    rev=frame.get('observationRevision')
    if not isinstance(rev,int) or not frame.get('callId') or not number(frame.get('durationMs')):return None
    sid,turn=row['sessionId'],row['turn']
    model,provider=turn.get('model') or '',turn.get('provider') or ''
    at=int(frame.get('measuredAt') or rev)
    fact={'kind':'model.request.metrics','version':1,'sessionId':sid,'turnId':turn['id'],
          'sourceCommandId':turn['id'],'eventSeq':rev,'eventId':'model:'+frame['callId'],
          'requestId':frame['callId'],'occurredAt':at,'durationMs':frame['durationMs'],
          'modelId':model,'providerId':provider}
    usage=frame.get('usage') or {}
    for field,key in [('inputTokens','prompt_tokens'),('outputTokens','completion_tokens'),
                      ('reasoningTokens','reasoning_tokens'),('cacheReadTokens','cached_tokens'),
                      ('cacheWriteTokens','cache_creation_input_tokens'),('totalTokens','total_tokens')]:
        if number(usage.get(key)):fact[field]=int(usage[key])
    weights,chars=frame.get('contextWeights'),frame.get('contextChars')
    if (frame['callState']!='completed' or not model or not provider or
        not all(isinstance(group,list) and len(group)==3 and all(number(n) for n in group)
                for group in (weights,chars)) or not sum(weights)):
        return fact,None
    categories=[{'id':key,'tokens':int(n),'chars':int(c)} for key,n,c in
                zip(('system_prompt','system_tool_schemas','messages'),weights,chars) if n or c]
    value={'sessionId':sid,'revision':rev,'phase':'request','measuredAt':at,
           'model':{'providerId':provider,'modelId':model,'contextWindow':None},
           'tokenMethod':'estimated','estimatedTokens':sum(c['tokens'] for c in categories),
           'freeTokens':None,'categories':categories}
    if 'inputTokens' in fact:
        value['providerInputTokens']=fact['inputTokens']
        if 'outputTokens' in fact:value['providerContextTokens']=fact['inputTokens']+fact['outputTokens']
    window=frame.get('contextWindow')
    if type(window) is int and window>0:
        value['model']['contextWindow']=window
        value['freeTokens']=max(0,window-value.get('providerContextTokens',value['estimatedTokens']))
    return fact,value


def _project_call(row,frame,current,prior):
    """One entry per observed HTTP call. SSE carries one delta, not the full list."""
    at,duration=frame.get('measuredAt'),frame.get('durationMs')
    if not number(at) or not number(duration):return
    previous=prior.get('detail',{})
    started=previous.get('startedAt',frame.get('startedAt'))
    if not number(started):started=max(0,round(at-duration))
    state=current.get('callState') or 'running'
    detail={**previous,'callId':frame['callId'],'state':state,
            'startedAt':started,'durationMs':duration,'usage':current['usage'].copy()}
    if state in ('completed','failed','cancelled'):detail['endedAt']=max(at,started)
    first=frame.get('firstTokenAt')
    if number(first) and started<=first<=at:detail.setdefault('firstTokenAt',first)
    ids=frame.get('toolCallIds')
    if isinstance(ids,list):
        detail['toolCallIds']=[k for k in ids[:512] if isinstance(k,str) and 0<len(k)<=512]
    calls=row['turn'].setdefault('modelCalls',[])
    index=prior.get('index',len(calls))
    if index>=len(calls):calls.append(detail)
    else:calls[index]=detail
    current.update(index=index,detail=detail)
    frame['modelCall']=detail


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
            'callState':frame.get('callState', prior.get('callState')),
            'weights':frame.get('contextWeights',prior.get('weights'))}
        if source=='relay':
            _project_call(row,frame,state[source][call_id],prior)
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
    if calls:
        # 合计用来计费，最后一次模型请求决定上下文占用，不能把所有步骤的 prompt 相加。
        last=next((item for item in reversed(calls.values()) if 'prompt_tokens' in item['usage']),None)
        if last:
            for key in ('prompt_tokens','completion_tokens'):
                if key in last['usage']:result['last_'+key]=last['usage'][key]
            weights=last.get('weights')
            if isinstance(weights,list) and len(weights)==3 and all(number(i) for i in weights) and sum(weights)>0:
                prompt=last['usage']['prompt_tokens']
                system,tools=[int(prompt*n/sum(weights)) for n in weights[:2]]
                result['contextBreakdown']={'systemTokens':system,'toolsTokens':tools,
                    'messageTokens':prompt-system-tools+last['usage'].get('completion_tokens',0)}
    row['turn']['usage'] = result
    frame['turnUsage']=result
    row['turn']['usageDiagnostics'] = diagnostics
