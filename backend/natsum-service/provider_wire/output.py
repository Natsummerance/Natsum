"""Local streaming subset of DeekSuck backend/protocol_bridge.py.

Only translate completed tool calls. No hosted search, storage, HTTP framework,
account or response-history dependencies enter the desktop distribution.
"""
import json
import time
from uuid import NAMESPACE_URL, uuid5


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


def msg_usage(u):
    return dict(input_tokens=u.get('prompt_tokens',0),output_tokens=u.get('completion_tokens',0))


class Output:
    def __init__(self, anth, model, ident, meta=None):
        self.anth, self.seq = anth, 0
        self.text = ''
        self.ident = ident
        self.text_index = 0
        self.meta = meta or {}
        self.calls = []
        self.usage = {}
        self.finish = None
        self.items = []
        self.obj = dict(id=('msg_' if anth else 'resp_')+ident, model=model)
        if anth:
            self.obj.update(type='message', role='assistant',content=self.items,stop_reason=None,
                            stop_sequence=None,usage=msg_usage({}))
        else:
            self.obj.update(object='response',created_at=self.meta.get('created_at',int(time.time())),status='in_progress',
                            error=None,incomplete_details=None,output=self.items,usage=None,
                            parallel_tool_calls=True,store=self.meta.get('store',False),
                            previous_response_id=self.meta.get('previous_response_id'))

    def event(self, name, /, **fields):
        if not self.anth:
            fields['sequence_number'] = self.seq
            self.seq += 1
        return ('event: '+name+'\ndata: '+dump(dict(type=name,**fields))+'\n\n').encode()

    def start(self):
        if self.anth:
            yield self.event('message_start',message=self.obj)
        else:
            yield self.event('response.created',response=self.obj)
            yield self.event('response.in_progress',response=self.obj)

    def delta(self, part):
        value = part.get('content')
        if value:
            if not self.text:
                if self.anth:
                    self.items.append(dict(type='text',text=''))
                    yield self.event('content_block_start',index=0,content_block=self.items[self.text_index])
                else:
                    self.text_index = len(self.items)
                    self.items.append(dict(type='message',id='msg_'+self.ident.replace('-',''), role='assistant',
                                           status='in_progress',content=[]))
                    yield self.event('response.output_item.added',output_index=self.text_index,item=self.items[self.text_index])
                    block = dict(type='output_text',text='',annotations=[])
                    self.items[self.text_index]['content'].append(block)
                    yield self.event('response.content_part.added',output_index=self.text_index,content_index=0,item_id=self.items[self.text_index]['id'],part=block)
            self.text += value
            if self.anth:
                yield self.event('content_block_delta',index=0,delta=dict(type='text_delta',text=value))
            else:
                yield self.event('response.output_text.delta',output_index=self.text_index,content_index=0,item_id=self.items[self.text_index]['id'],delta=value)

    def end(self):
        short = self.finish == 'length'
        if self.text:
            if self.anth:
                self.items[self.text_index]['text'] = self.text
                yield self.event('content_block_stop',index=0)
            else:
                item = self.items[self.text_index]
                item['status'] = 'incomplete' if short else 'completed'
                item['content'][0]['text'] = self.text
                indices = dict(output_index=self.text_index,content_index=0,item_id=item['id'])
                yield self.event('response.output_text.done',**indices,text=self.text)
                yield self.event('response.content_part.done',**indices,part=item['content'][0])
                yield self.event('response.output_item.done',output_index=self.text_index,item=item)
        yield from self.emit_calls()
        usage = msg_usage(self.usage)
        cached = (self.usage.get('prompt_tokens_details') or {}).get('cached_tokens', 0)
        if self.anth and cached:
            usage['cache_read_input_tokens'] = cached
            usage['input_tokens'] = max(0, usage['input_tokens'] - cached)
        self.obj.update(usage=usage)
        if self.anth:
            stop = 'max_tokens' if short else ('tool_use' if self.calls else 'end_turn')
            self.obj['stop_reason'] = stop
            yield self.event('message_delta',delta=dict(stop_reason=stop,stop_sequence=None),usage=usage)
            yield self.event('message_stop')
        else:
            usage.update(total_tokens=self.usage.get('total_tokens',sum(usage.values())),
                         input_tokens_details={'cached_tokens':(self.usage.get('prompt_tokens_details') or {}).get('cached_tokens',0)},
                         output_tokens_details={'reasoning_tokens':(self.usage.get('completion_tokens_details') or {}).get('reasoning_tokens',0)})
            self.obj.update(status='incomplete' if short else 'completed',
                            incomplete_details={'reason':'max_output_tokens'} if short else None)
            yield self.event('response.'+self.obj['status'],response=self.obj)

    def emit_calls(self):
        for call in self.calls:
            index = len(self.items)
            args = call["args"]
            base = {"name": call["name"], "id": call["id"]}
            if self.anth:
                item = dict(base, type="tool_use", input={})
                yield self.event("content_block_start", index=index, content_block=item)
                yield self.event("content_block_delta", index=index,
                                 delta={"type": "input_json_delta", "partial_json": dump(args)})
                item["input"] = args
                yield self.event("content_block_stop", index=index)
            else:
                custom = call["custom"]
                uid = ("ctc_" if custom else "fc_") + uuid5(NAMESPACE_URL, self.ident + ":" + str(index)).hex
                item = dict(type="custom_tool_call" if custom else "function_call", id=uid,
                            call_id=base["id"], name=base["name"], status="in_progress")
                if call.get("namespace"):
                    item["namespace"] = call["namespace"]
                field = "input" if custom else "arguments"
                content = args["input"] if custom else dump(args)
                item[field] = ""
                yield self.event("response.output_item.added", output_index=index, item=item)
                prefix = "response." + item["type"] + "_" + field
                yield self.event(prefix + ".delta", output_index=index, item_id=uid, delta=content)
                item.update(status="completed", **{field: content})
                yield self.event(prefix + ".done", output_index=index, item_id=uid,
                                 name=item["name"], **{field: content})
                yield self.event("response.output_item.done", output_index=index, item=item)
            self.items.append(item)


class ChatOutput:
    def __init__(self, model, ident):
        self.base = dict(id="chatcmpl-" + ident, created=int(time.time()), model=model)
        self.obj = dict(self.base, object="chat.completion", choices=[])
        self.text = ""
        self.calls = []
        self.usage = {}
        self.finish = None

    def event(self, delta, finish=None):
        obj = dict(self.base, object="chat.completion.chunk",
                   choices=[dict(index=0, delta=delta, finish_reason=finish)])
        if finish:
            obj["usage"] = self.usage
        return ("data: " + dump(obj) + "\n\n").encode()

    def start(self):
        yield self.event({"role": "assistant", "content": ""})

    def delta(self, part):
        self.text += part.get("content", "")
        yield self.event(part)

    def end(self):
        message = {"role": "assistant", "content": self.text or None}
        for index, call in enumerate(self.calls):
            fn = {"name": call["name"], "arguments": dump(call["args"])}
            item = {"id": call["id"], "type": "function", "function": fn}
            message.setdefault("tool_calls", []).append(item)
            yield self.event({"tool_calls": [dict(item, index=index)]})
        finish = "length" if self.finish == "length" else "tool_calls" if self.calls else "stop"
        self.obj.update(choices=[dict(index=0, message=message, finish_reason=finish)], usage=self.usage)
        yield self.event({}, finish)
        yield b"data: [DONE]\n\n"
