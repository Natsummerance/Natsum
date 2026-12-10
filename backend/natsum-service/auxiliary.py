"""Route native summary requests to the existing on-demand 9B service.

Kernels still select cut points and commit their own checkpoints. This module
only adapts their wire format around the retained OpenAI summary endpoint.
"""
import http.client
import json
import os
import re
from urllib.parse import unquote,urlsplit
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

from omlx import ModelError
from local_services import connection,parse_endpoint,settings

ROOT=Path(__file__).resolve().parents[2]
LOOP_SUMMARY_SYSTEM=("You summarize the older part of a conversation between a user and a coding agent. "
    "Your summary replaces that part, and the agent continues the work from it. Keep the user's goals and requests, "
    "decisions and constraints, file paths, commands, errors and their fixes, what is done and what remains to do. "
    "Be short and exact. Write only the summary.")


def auxiliary_config():
    cfg={'model_id':'qwen3.5-9b-abliterated-4bit','port':8014,'max_output_tokens':32768,
         'native_context_tokens':262144,'pipeline_context_tokens':2097152}
    from pi_config import compactor_config_path
    path=Path(os.environ.get('NATSUM_CONTEXT_CONFIG') or compactor_config_path() or ROOT.parents[1]/'configs/context-compaction/service.json')
    if path.is_file():
        cfg.update(json.loads(path.read_text()))
        cfg['_config_path']=str(path)
    return cfg


def ensure_broker(config=None):
    cfg=config or auxiliary_config()
    target=parse_endpoint(settings().get('auxiliaryBaseUrl') or f"http://127.0.0.1:{cfg['port']}")
    def status():
        conn=connection(target,3)
        try:
            conn.request('GET',target['prefix']+'/status');reply=conn.getresponse();value=json.loads(reply.read())
            if reply.status!=200 or value.get('model')!=cfg['model_id']:raise OSError('Wrong auxiliary service')
            return target
        finally:conn.close()
    try:return status()
    except OSError:
        control=Path(cfg.get('_config_path','')).parent.parent/'context_compactor_control.py'
        if not control.is_file():raise ModelError(503,'auxiliary_unavailable','请配置现有 9B 辅助服务，或登录 DeekSuck 使用本站辅助服务')
        try:subprocess.run([sys.executable,'-B',str(control),'--ensure'],check=True,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=20)
        except (OSError,subprocess.SubprocessError) as error:raise ModelError(503,'auxiliary_unavailable','9B 辅助服务尚未就绪；没有改用聊天模型') from error
        return status()


def is_compaction(path,body,headers,active,server):
    if path=='/v1/messages/count_tokens' or ':countTokens' in path:return False
    if native_title(headers,active):return True
    if active.executor=='zcode' and headers.get('x-zcode-query-source')=='compact':return True
    cfg=auxiliary_config()
    requested_model=body.get('model') or google_path_model(path)
    if requested_model in (cfg['model_id'],cfg['model_id']+'-title') or path=='/v1/responses/compact':return True
    metadata=body.get('client_metadata',{})
    if not isinstance(metadata,dict):metadata={}
    frames=[metadata,body.get('metadata',{})]
    for value in (headers.get('x-codex-turn-metadata'),metadata.get('x-codex-turn-metadata')):
        try:frames.append(json.loads(value))
        except (TypeError,ValueError):pass
    if active.executor=='codex' and any(isinstance(f,dict) and f.get('request_kind')=='compaction' for f in frames):return True
    if active.executor=='loop' and not body.get('tools'):
        return any(m.get('role')=='system' and m.get('content')==LOOP_SUMMARY_SYSTEM for m in body.get('messages',[]) if isinstance(m,dict))
    if active.executor in ('zcode','claude'):
        messages=summary_messages(path,body)
        last=messages[-1] if messages else {}
        text=last.get('content')
        if isinstance(text,list) and all(isinstance(part,dict) and part.get('type') in ('text','input_text') and isinstance(part.get('text'),str) for part in text):
            text='\n'.join(part['text'] for part in text)
        # Pinned ZCode 0.18.3 emits this native compact request without a
        # purpose header. Match its complete opening contract, never a keyword
        # in ordinary conversation or tool output.
        native_prompt=last.get('role')=='user' and isinstance(text,str) and text.startswith('CRITICAL: Respond with TEXT ONLY. Do NOT call any tools.\n\n- Do NOT use Read, Bash, Grep, Glob, Edit, Write, or ANY other tool.') and '\n\nYour task is to create a detailed summary of the conversation so far,' in text
        if native_prompt and active.executor=='zcode':server.auxiliary_phase=True
        return native_prompt and (active.executor=='zcode' or bool(getattr(server,'auxiliary_phase',False)))
    return False


def native_title(headers,active):
    # This value comes from the original kernel's private model request, not
    # from words that happen to occur in a user message or tool output.
    return active.executor=='zcode' and headers.get('x-zcode-query-source')=='session_title'


IMAGE_EVIDENCE='[图像保留在原始会话；文字压缩不重新解读图像]'


def evidence_value(value):
    if isinstance(value,dict):
        if value.get('type') in ('image','image_url','input_image'):
            return IMAGE_EVIDENCE
        if value.get('type')=='base64' and str(value.get('media_type','')).startswith('image/'):
            return IMAGE_EVIDENCE
        return {key:evidence_value(item) for key,item in value.items()}
    if isinstance(value,list):return [evidence_value(item) for item in value]
    if isinstance(value,str) and value.startswith('data:image/'):return IMAGE_EVIDENCE
    return value


def evidence_content(content):
    if isinstance(content,str):return content
    if not isinstance(content,list):return '' if content is None else json.dumps(evidence_value(content),ensure_ascii=False)
    parts=[]
    for block in content:
        if isinstance(block,dict) and block.get('type') in ('text','input_text','output_text'):
            parts.append(str(block.get('text','')))
        else:
            value=evidence_value(block)
            parts.append(value if isinstance(value,str) else '[历史原生内容块]\n'+json.dumps(value,ensure_ascii=False))
    return '\n'.join(parts)


def google_path_model(path):
    match=re.search(r'/models/([^/:?]+):',path)
    return unquote(match.group(1)) if match else None


def google_parts(parts):
    if isinstance(parts,str):return parts
    if not isinstance(parts,list):return evidence_content(parts)
    result=[]
    for part in parts:
        if isinstance(part,dict) and isinstance(part.get('text'),str):result.append(part['text'])
        elif isinstance(part,dict) and any(key in part for key in ('inlineData','inline_data','fileData','file_data')):result.append(IMAGE_EVIDENCE)
        else:result.append('[历史原生内容块]\n'+json.dumps(evidence_value(part),ensure_ascii=False))
    return '\n'.join(result)


def summary_messages(path,body):
    if re.match(r'^/v1(?:beta)?/models/',path):
        result=[]
        system=body.get('systemInstruction') or body.get('system_instruction')
        if system:result.append({'role':'system','content':google_parts(system.get('parts',[]))})
        for item in body.get('contents',[]):
            result.append({'role':'assistant' if item.get('role')=='model' else 'user','content':google_parts(item.get('parts',[]))})
        return result
    if re.match(r'^/v1(?:beta)?/interactions(?:[/?]|$)',path):
        values=body.get('input',[])
        if isinstance(values,str):values=[{'role':'user','content':values}]
        result=[]
        if body.get('system_instruction'):result.append({'role':'system','content':evidence_content(body['system_instruction'])})
        for item in values:
            if isinstance(item,dict):result.append({'role':'assistant' if item.get('role') in ('assistant','model') else 'user','content':google_parts(item.get('content',item.get('parts',item)))})
        return result
    if path.startswith('/v1/responses'):
        values=body.get('input',[])
        if isinstance(values,str):values=[{'role':'user','content':values}]
        result=[{'role':'system','content':body['instructions']}] if isinstance(body.get('instructions'),str) else []
        for item in values:
            if isinstance(item,dict):
                result.append({'role':item.get('role') or 'assistant','content':item.get('content') if item.get('type') in (None,'message') else json.dumps(item,ensure_ascii=False)})
        return result
    result=[dict(message) for message in body.get('messages',[]) if isinstance(message,dict)]
    if path=='/v1/messages':
        # The retained text-only Broker understands OpenAI tool_calls. Preserve
        # Anthropic native tool blocks as evidence rather than losing them in
        # its text projection; image bytes never enter the summary prompt.
        result=[{**message,'content':evidence_content(message.get('content'))} for message in result]
    if body.get('system'):result.insert(0,{'role':'system','content':evidence_content(body['system'])})
    return result


def native_result(path,text,usage,model,identifier):
    if re.match(r'^/v1(?:beta)?/models/',path):
        result={'candidates':[{'index':0,'content':{'role':'model','parts':[{'text':text}]},'finishReason':'STOP'}],'modelVersion':model}
        if usage:result['usageMetadata']={'promptTokenCount':usage['prompt_tokens'],'candidatesTokenCount':usage['completion_tokens'],'totalTokenCount':usage['total_tokens']}
        return result
    if re.match(r'^/v1(?:beta)?/interactions(?:[/?]|$)',path):
        result={'id':'int_'+identifier,'object':'interaction','status':'completed','model':model,'steps':[{'type':'model_output','content':[{'type':'text','text':text}]}]}
        if usage:result['usage']={'total_input_tokens':usage['prompt_tokens'],'total_output_tokens':usage['completion_tokens'],'total_tokens':usage['total_tokens']}
        return result
    if path.startswith('/v1/responses'):
        output={'id':'msg_'+identifier,'type':'message','status':'completed','role':'assistant','content':[{'type':'output_text','text':text,'annotations':[]}]}
        return {'id':'resp_'+identifier,'object':'response','status':'completed','model':model,'output':[output],
                **({'usage':{'input_tokens':usage['prompt_tokens'],'output_tokens':usage['completion_tokens'],'total_tokens':usage['total_tokens']}} if usage else {})}
    if path=='/v1/messages':
        return {'id':'msg_'+identifier,'type':'message','role':'assistant','model':model,'content':[{'type':'text','text':text}],
                'stop_reason':'end_turn','stop_sequence':None,
                **({'usage':{'input_tokens':usage['prompt_tokens'],'output_tokens':usage['completion_tokens']}} if usage else {})}
    return {'id':'chatcmpl_'+identifier,'object':'chat.completion','model':model,'choices':[{'index':0,'message':{'role':'assistant','content':text},'finish_reason':'stop'}],**({'usage':usage} if usage else {})}


def stream_frames(path,result):
    if re.match(r'^/v1(?:beta)?/models/',path):return [(None,result)]
    if re.match(r'^/v1(?:beta)?/interactions(?:[/?]|$)',path):
        return [('interaction.created',{'event_type':'interaction.created','interaction':{**result,'status':'in_progress','outputs':[]}}),
                ('step.start',{'event_type':'step.start','index':0,'step':{'type':'model_output'}}),
                ('step.delta',{'event_type':'step.delta','index':0,'delta':result['steps'][0]['content'][0]}),
                ('step.stop',{'event_type':'step.stop','index':0}),
                ('interaction.completed',{'event_type':'interaction.completed','interaction':{key:value for key,value in result.items() if key!='steps'}})]
    if path.startswith('/v1/responses'):
        item=result['output'][0];identifier=item['id'];text=item['content'][0]['text']
        return [('response.created',{'type':'response.created','response':{**result,'status':'in_progress','output':[]}}),
                ('response.output_item.added',{'type':'response.output_item.added','output_index':0,'item':{**item,'status':'in_progress','content':[]}}),
                ('response.content_part.added',{'type':'response.content_part.added','item_id':identifier,'output_index':0,'content_index':0,'part':{'type':'output_text','text':'','annotations':[]}}),
                ('response.output_text.delta',{'type':'response.output_text.delta','item_id':identifier,'output_index':0,'content_index':0,'delta':text}),
                ('response.output_text.done',{'type':'response.output_text.done','item_id':identifier,'output_index':0,'content_index':0,'text':text}),
                ('response.output_item.done',{'type':'response.output_item.done','output_index':0,'item':item}),
                ('response.completed',{'type':'response.completed','response':result})]
    if path=='/v1/messages':
        return [('message_start',{'type':'message_start','message':{**result,'content':[],'stop_reason':None}}),
                ('content_block_start',{'type':'content_block_start','index':0,'content_block':{'type':'text','text':''}}),
                ('content_block_delta',{'type':'content_block_delta','index':0,'delta':{'type':'text_delta','text':result['content'][0]['text']}}),
                ('content_block_stop',{'type':'content_block_stop','index':0}),
                ('message_delta',{'type':'message_delta','delta':{'stop_reason':'end_turn','stop_sequence':None},
                    **({'usage':{'output_tokens':result['usage']['output_tokens']}} if result.get('usage') else {})}),
                ('message_stop',{'type':'message_stop'})]
    base={k:result[k] for k in ('id','model')};base.update(object='chat.completion.chunk',created=int(time.time()))
    return [(None,{**base,'choices':[{'index':0,'delta':result['choices'][0]['message'],'finish_reason':None}]}),
            (None,{**base,'choices':[{'index':0,'delta':{},'finish_reason':'stop'}],**({'usage':result['usage']} if result.get('usage') else {})})]


def forward_summary(handler,path,body,active):
    cfg=auxiliary_config();bridge=getattr(active,'model_bridge',handler.server.bridge)
    title=native_title(handler.headers,active) or (body.get('model') or google_path_model(path))==cfg['model_id']+'-title'
    if hasattr(bridge,'account'):
        target=dict(bridge.account.target());target['prefix']+='/api/harness/auxiliary'
        headers=bridge._headers(active)
    else:
        target=ensure_broker(cfg);headers={'Content-Type':'application/json'}
    if title:
        messages=summary_messages(path,body)
        topic=next((m.get('content') for m in reversed(messages) if m.get('role')=='user'),'')
        if not isinstance(topic,str):topic=json.dumps(topic,ensure_ascii=False)
        title_path='/title' if hasattr(bridge,'account') else '/v1/auxiliary/title'
        conn=connection(target,180)
        try:
            conn.connect();active.bind(conn)
            conn.request('POST',target['prefix']+title_path,json.dumps({'text':topic[:4096]},ensure_ascii=False).encode(),headers)
            reply=conn.getresponse();value=json.loads(reply.read())
            if reply.status!=200 or not isinstance(value.get('title'),str) or not value['title'].strip():
                raise ModelError(503,'auxiliary_title_failed','9B 标题服务未完成；没有改用聊天模型')
            result=native_result(path,value['title'],None,cfg['model_id'],uuid4().hex)
            handler.send_response(200)
            if body.get('stream') or ':streamGenerateContent' in path:
                handler.send_header('Content-Type','text/event-stream');handler.end_headers()
                for event,frame in stream_frames(path,result):
                    handler.wfile.write(((('event: '+event+'\n') if event else '')+'data: '+json.dumps(frame,ensure_ascii=False)+'\n\n').encode())
                if path=='/v1/chat/completions':handler.wfile.write(b'data: [DONE]\n\n')
            else:
                raw=json.dumps(result,ensure_ascii=False).encode();handler.send_header('Content-Type','application/json');handler.send_header('Content-Length',str(len(raw)));handler.end_headers();handler.wfile.write(raw)
            handler.wfile.flush();return
        finally:conn.close()
    payload={'model':cfg['model_id'],'messages':summary_messages(path,body),'stream':True,'max_tokens':cfg['max_output_tokens']}
    conn=connection(target,1800);sent=False
    try:
        conn.connect();active.bind(conn)
        conn.request('POST',target['prefix']+'/v1/chat/completions',body=json.dumps(payload,ensure_ascii=False).encode(),headers=headers)
        reply=conn.getresponse()
        if reply.status!=200:raise ModelError(reply.status,'auxiliary_failed','9B 压缩服务拒绝请求；没有改用聊天模型')
        streaming=body.get('stream') is True or ':streamGenerateContent' in path
        if streaming:
            handler.send_response(200);handler.send_header('Content-Type','text/event-stream');handler.send_header('Cache-Control','no-store');handler.end_headers();sent=True
        text='';usage=None;done=False
        for raw in reply:
            if active.cancelled.is_set():raise ModelError(409,'cancelled','9B 压缩已取消')
            if raw.startswith(b':') and streaming:
                handler.wfile.write(raw+b'\n');handler.wfile.flush()
            if not raw.startswith(b'data:'):continue
            value=raw[5:].strip()
            if value==b'[DONE]':done=True;break
            frame=json.loads(value)
            if frame.get('error'):raise ModelError(503,'auxiliary_failed','9B 压缩未完成；保留原会话且没有改用聊天模型')
            for choice in frame.get('choices',[]):text+=choice.get('delta',{}).get('content') or ''
            if isinstance(frame.get('usage'),dict):usage=frame['usage']
        if not done or not text.strip() or not isinstance(usage,dict) or any(type(usage.get(k)) is not int or usage[k]<0 for k in ('prompt_tokens','completion_tokens','total_tokens')):
            raise ModelError(503,'auxiliary_incomplete','9B 压缩未返回完整摘要及用量；原会话保留')
        result=native_result(path,text,usage,cfg['model_id'],uuid4().hex)
        if not streaming:
            raw=json.dumps(result,ensure_ascii=False).encode();handler.send_response(200);handler.send_header('Content-Type','application/json');handler.send_header('Content-Length',str(len(raw)));handler.end_headers();handler.wfile.write(raw)
        else:
            for event,frame in stream_frames(path,result):
                handler.wfile.write(((('event: '+event+'\n') if event else '')+'data: '+json.dumps(frame,ensure_ascii=False)+'\n\n').encode())
            if path=='/v1/chat/completions':handler.wfile.write(b'data: [DONE]\n\n')
            handler.wfile.flush()
        handler.server.usage=usage or {}
    except ModelError as error:
        active.auxiliary_failed=True
        handler.server.auxiliary_failed=True
        handler.server.issue=error.message
        if not sent:raise
        frame={'type':'error','error':{'type':'auxiliary_error','message':error.message}}
        handler.wfile.write(('event: error\ndata: '+json.dumps(frame)+'\n\n').encode());handler.wfile.flush()
    except (OSError,ValueError,http.client.HTTPException):
        active.auxiliary_failed=True
        handler.server.auxiliary_failed=True
        raise
    finally:conn.close()
