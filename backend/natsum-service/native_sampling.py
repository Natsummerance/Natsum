"""Bound Gloom MCP App sampling over the current Natsum provider.

The original desktop service owns the request / image / result schemas.
The selected chat may have no ZCode provider or persisted ZCode session.
Reuse the authenticated stateless workspace model request in either case.
"""
import base64
import threading
from uuid import uuid4

from omlx import ModelError, OmlxBridge
from workspace_model import generate_workspace_text


def _invalid(reason):
    raise ModelError(400,'invalid_mcp_sampling',reason)


def dispatch(owner,bridge,sid,binding,operation_id,request,*,principal):
    from native_control import sandbox_account
    key=(sid,binding['instance']['token'])
    with owner.lock:row=owner._zcode_ui_instances.get(key)
    if (not row or owner.closed.is_set() or row['account']!=principal or principal!=sandbox_account(owner.server) or
            any(row[name]!=binding[name] for name in ('pluginId','serverName','instance'))):
        raise ModelError(403,'sandbox_mismatch','采样未绑定到本机已打开的交互页面')
    def validate():
        wire={name:binding[name] for name in ('pluginId','serverName','instance')}
        owner._mcp_ui_request({'sessionId':sid},bridge,'mcp/uiValidateInstance',wire)
    def run(sample):
        sample.check()
        sample.principal=principal
        validate()
        if (set(request)-{'messages','includeContext','systemPrompt','maxTokens','modelPreferences','metadata','_meta'}
                or request.get('includeContext','none')!='none' or not isinstance(request.get('systemPrompt',''),str)
                or not isinstance(request.get('messages'),list) or not 1<=len(request['messages'])<=64
                or type(request.get('maxTokens')) is not int or not 0<request['maxTokens']<2**53):
            _invalid('采样只接受页面显式提供的内容')
        # Read the session's authoritative model snapshot. A global last-used
        # model, another session or an app-provided model hint is never a fallback.
        config,_,turns,_=owner.projection._thin_facts(sid)
        selected=owner.projection._selection(config,turns)
        if not selected or bridge is None:
            raise ModelError(409,'model_required','此会话尚未选择模型')
        from model_services import registered_model
        if not registered_model(bridge, selected['providerId'], selected['modelId']):
            raise ModelError(409,'sampling_provider_unavailable','此提供商未启用本机交互页面采样')
        if selected['providerId']=='DeekSuck' and row['account'][1] is None:
            raise ModelError(401,'not_authenticated','请登录当前 DeekSuck 账号')
        if turns:
            last=turns[-1]
            if (last.get('model')==selected['modelId'] and last.get('provider')==selected['providerId']
                    and last.get('effort')):
                selected.setdefault('options',{}).setdefault('reasoningLevel',last['effort'])
        result=sample.complete(owner.server,bridge,selected)
        sample.check()
        validate()
        return result
    return row['sampling'].call(row['sampleKey'],operation_id,request,run)


class AppSampling:
    """The caller's original instance owns cancellation and the operation ledger."""
    def __init__(self):
        self.lock=threading.RLock()
        self.seen={}
        self.active={}

    def register(self,key):
        with self.lock:self.seen.setdefault(key,set())

    def release(self,key,*,only_if_idle=False):
        with self.lock:
            active=self.active.get(key)
            if only_if_idle:return not active
            self.seen.pop(key,None)
        if active:active.cancel()
        return True

    def call(self,key,operation_id,request,run):
        with self.lock:
            previous=self.seen.get(key)
            if previous is None:raise ModelError(409,'inactive_sandbox','交互页面已释放')
            if operation_id not in previous and len(previous)>=4096:
                raise ModelError(409,'sampling_limit','本页采样记录已满，请重新打开页面')
            if request is None:
                previous.add(operation_id)
                current=self.active.get(key)
                if not current or current.id!=operation_id:return {'cancelled':False}
                return {'cancelled':current.cancel()}
            if operation_id in previous:raise ModelError(409,'duplicate_sampling','采样操作已经处理，不会重放')
            if (key in self.active or len(self.active)>=8 or
                    sum(1 for item in self.active if item[:2]==key[:2])>=4):
                raise ModelError(409,'sampling_busy','此页面或会话的采样正忙')
            previous.add(operation_id)
            current=self.active[key]=_Sample(operation_id,request)
        timer=threading.Timer(60,current.cancel)
        timer.daemon=True
        timer.start()
        try:
            result=run(current)
            current.check()
            return result
        except Exception:
            current.check()
            raise
        finally:
            timer.cancel()
            with self.lock:self.active.pop(key,None)


class _Sample:
    def __init__(self,operation_id,request):
        self.id,self.request=operation_id,request
        self.lock=threading.Lock()
        self.active=None
        self.cancelled=False

    def check(self):
        if self.cancelled:raise ModelError(409,'sampling_cancelled','采样已取消或超时')

    def cancel(self):
        with self.lock:
            if self.cancelled:return False
            self.cancelled=True
            active=self.active
        if active:active.cancel()
        return True

    def bind(self,active,request,payload,bridge):
        from deeksuck_models import DeekSuckModels
        frozen=getattr(active,'model_bridge',bridge)
        from provider_models import ProviderModels
        expected={'deeksuck': DeekSuckModels, 'personal': ProviderModels}.get(self.service, OmlxBridge)
        if type(frozen) is DeekSuckModels:
            account=frozen._session()
            if (account['origin'],account['user']['id'])!=self.principal:
                raise ModelError(403,'sandbox_mismatch','当前模型与页面账号不同')
        with self.lock:
            self.check()
            if (type(frozen) is not expected or getattr(active,'provider',self.provider)!=self.provider
                    or (expected is OmlxBridge and frozen.service_name!=self.service)
                    or payload.get('model')!=request['model'] or payload.get('reasoning_effort')!=request['effort']):
                raise ModelError(409,'sampling_model_changed','模型或思考档位已更改，采样未发送')
            self.active=active

    def options(self,model,values):
        self.check()
        self.provider,self.service=model.get('provider'),model.get('service')
        personal = (self.service == 'personal' and self.provider not in ('oMLX', 'DeekSuck') and model.get('apiType'))
        if not personal and (self.provider,self.service) not in {('oMLX','omlx'),('oMLX','splash'),('DeekSuck','deeksuck')}:
            raise ModelError(409,'sampling_provider_unavailable','此模型不可用于采样')
        formats=model.get('inputFormats') or ['text']
        if any(part['type'] not in formats for _,parts in self.messages for part in parts):
            _invalid('当前模型不支持此采样内容类型')
        requested=values.get('reasoningLevel',model.get('defaultEffort'))
        efforts=model.get('efforts') or []
        if not efforts and requested=='none':requested=None
        if (efforts and requested not in efforts) or (not efforts and requested):
            raise ModelError(409,'sampling_effort_unavailable','本会话的思考档位不可用，未自动调整')
        capacity=model.get('maxOutputTokens')
        maximum=values.get('maxOutputTokens',capacity)
        if any(type(v) is not int or v<=0 for v in (maximum,capacity)):_invalid('模型输出上限不可确认')
        return {'reasoningLevel':requested,'maxOutputTokens':min(self.request['maxTokens'],maximum,capacity)}

    def project(self,protocol,body):
        # Keep official multimodal blocks. Neither plugin metadata, model
        # preferences nor the parent conversation are part of this request.
        from provider_wire.request import parts
        rows = body.get('messages') or body.get('contents') or body.get('input')
        if not isinstance(rows, list):_invalid('采样模型协议已改变')
        for row,(_,blocks) in zip(rows[-len(self.messages):],self.messages,strict=True):
            values = []
            for block in blocks:
                if block['type'] == 'text':
                    values.append({'text':block['text']} if protocol == 'google-generative-ai' else
                                  {'type': 'input_text' if protocol == 'openai-responses' else 'text', 'text':block['text']})
                else:
                    values.extend(parts([{'type':'image', 'source':{'type':'base64',
                        'media_type':block['mimeType'], 'data':block['data']}}], protocol))
            row['parts' if protocol == 'google-generative-ai' else 'content'] = values

    def complete(self,server,bridge,selection):
        self.messages=[]
        messages=[]
        if 'systemPrompt' in self.request:messages.append({'role':'system','content':self.request['systemPrompt']})
        size=len(self.request.get('systemPrompt','').encode())
        count=0
        for row in self.request['messages']:
            if not isinstance(row,dict) or set(row)!={'role','content'} or row['role'] not in ('user','assistant'):
                _invalid('采样消息格式无效')
            parts=row['content'] if isinstance(row['content'],list) else [row['content']]
            count+=len(parts)
            if not parts or count>64:_invalid('采样内容块无效')
            for block in parts:
                if not isinstance(block,dict):_invalid('采样内容无效')
                if block.get('type')=='text' and isinstance(block.get('text'),str):
                    size+=len(block['text'].encode())
                elif (block.get('type')=='image' and block.get('mimeType') in ('image/png','image/jpeg','image/webp')
                        and isinstance(block.get('data'),str) and block['data']):
                    try:decoded=len(base64.b64decode(block['data'],validate=True))
                    except ValueError:_invalid('采样图片无效')
                    if decoded>4*1024**2:_invalid('采样图片过大')
                    size+=decoded
                else:_invalid('采样仅接受纯文本或内嵌图片')
                if size>8*1024**2:_invalid('采样内容过大')
            self.messages.append((row['role'],parts))
            messages.append({'role':row['role'],'content':''.join(b['text'] for b in parts if b['type']=='text')})
        result=generate_workspace_text(server,bridge,{'requestId':'mcp-app-'+uuid4().hex,
            'selection':selection,'messages':messages},sampling=self)
        self.check()
        reason=result.get('finishReason')
        if result.get('toolCalls') or not reason or reason in ('error','unknown','tool_calls','tool-calls','tool_use'):
            raise ModelError(502,'unsupported_sampling_result','采样未返回完整的文本回答')
        stop={'length':'maxTokens','max_tokens':'maxTokens','max_output_tokens':'maxTokens','MAX_TOKENS':'maxTokens',
              'stop':'endTurn','end_turn':'endTurn','STOP':'endTurn','completed':'endTurn','stop_sequence':'stopSequence'}
        return {'role':'assistant','model':selection['modelId'],'content':{'type':'text','text':result['text']},
                'stopReason':stop.get(reason,reason)}
