"""One provider request for the original workspace text/tool-call contract.

Uses the same selected/frozen ProviderRegistry transport and SSE collector.
It never executes a returned function, starts an agent, or writes a session.
"""
import copy
import json
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4
from omlx import ModelError
from model_services import models_for
from tool_wire import Round,request_stream,CHAT,RESPONSES,MESSAGES
from native_usage import normalize


def wire_body(protocol,model,messages,tools,maximum):
    body={'model':model,'stream':True}
    if protocol=='openai-chat-completions':
        result=[]
        for message in messages:
            row={'role':message['role'],'content':message['content']}
            if message['role']=='tool':row['tool_call_id']=message['toolCallId']
            if message.get('toolCalls'):row['tool_calls']=[{'id':call['id'],'type':'function','function':{'name':call['name'],'arguments':json.dumps(call['input'])}} for call in message['toolCalls']]
            result.append(row)
        body.update(messages=result,max_tokens=maximum,stream_options={'include_usage':True})
        if tools:body['tools']=[{'type':'function','function':{'name':tool['name'],'description':tool.get('description',''),'parameters':tool['inputSchema']}} for tool in tools]
        return CHAT,body
    system=[message['content'] for message in messages if message['role']=='system']
    if protocol=='openai-responses':
        result=[]
        for message in messages:
            if message['role']=='tool':result.append({'type':'function_call_output','call_id':message['toolCallId'],'output':message['content']});continue
            if message['content']:result.append({'role':message['role'],'content':message['content']})
            result.extend({'type':'function_call','call_id':call['id'],'name':call['name'],'arguments':json.dumps(call['input'])} for call in message.get('toolCalls',[]))
        body.update(input=result,max_output_tokens=maximum)
        if tools:body['tools']=[{'type':'function','name':tool['name'],'description':tool.get('description',''),'parameters':tool['inputSchema']} for tool in tools]
        return RESPONSES,body
    if protocol=='anthropic-messages':
        result=[]
        for message in messages:
            if message['role']=='system':continue
            if message['role']=='tool':result.append({'role':'user','content':[{'type':'tool_result','tool_use_id':message['toolCallId'],'content':message['content'],'is_error':message.get('isError',False)}]});continue
            parts=[{'type':'text','text':message['content']}] if message['content'] else []
            parts.extend({'type':'tool_use','id':call['id'],'name':call['name'],'input':call['input']} for call in message.get('toolCalls',[]))
            result.append({'role':message['role'],'content':parts})
        body.update(messages=result,max_tokens=maximum)
        if system:body['system']='\n\n'.join(system)
        if tools:body['tools']=[{'name':tool['name'],'description':tool.get('description',''),'input_schema':tool['inputSchema']} for tool in tools]
        return MESSAGES,body
    if protocol=='google-generative-ai':
        contents=[]
        for message in messages:
            if message['role']=='system':continue
            if message['role']=='tool':contents.append({'role':'user','parts':[{'functionResponse':{'id':message['toolCallId'],'name':message['toolName'],'response':{'output':message['content'],**({'error':True} if message.get('isError') else {})}}}]});continue
            parts=[{'text':message['content']}] if message['content'] else []
            parts.extend({'functionCall':{'id':call['id'],'name':call['name'],'args':call['input']}} for call in message.get('toolCalls',[]))
            contents.append({'role':'model' if message['role']=='assistant' else 'user','parts':parts})
        body={'contents':contents,'generationConfig':{'maxOutputTokens':maximum}}
        if system:body['systemInstruction']={'parts':[{'text':value} for value in system]}
        if tools:body['tools']=[{'functionDeclarations':[{'name':tool['name'],'description':tool.get('description',''),'parametersJsonSchema':tool['inputSchema']} for tool in tools]}]
        return '/v1beta/models/'+quote(model,safe='')+':streamGenerateContent?alt=sse',body
    if protocol=='google-interactions':
        # Stateless original execution steps, including client tool replies.
        # https://aistudio.google.com/docs/streaming (step.* protocol)
        steps=[]
        for message in messages:
            if message['role']=='system':continue
            if message['role']=='tool':steps.append({'type':'function_result','call_id':message['toolCallId'],'name':message['toolName'],'result':message['content'],'is_error':message.get('isError',False)});continue
            if message['content']:steps.append({'type':'model_output' if message['role']=='assistant' else 'user_input','content':[{'type':'text','text':message['content']}]})
            steps.extend({'type':'function_call','id':call['id'],'name':call['name'],'arguments':call['input']} for call in message.get('toolCalls',[]))
        body.update(input=steps,store=False,generation_config={'max_output_tokens':maximum})
        if system:body['system_instruction']='\n\n'.join(system)
        if tools:body['tools']=[{'type':'function','name':tool['name'],'description':tool.get('description',''),'parameters':tool['inputSchema']} for tool in tools]
        return '/v1beta/interactions',body
    raise ModelError(409,'model_protocol_adapter_missing','此模型协议的工作区文本适配尚未接入')


def generate_workspace_text(server,bridge,params,*,sampling=None):
    selection=params.get('selection') or server.preferences.call({},server.history)['values'].get('gloom.nativeModelSelection')
    if not isinstance(selection,dict):raise ModelError(409,'model_required','请先选择模型')
    model=next((row for row in models_for(bridge,selection.get('providerId'),selection.get('modelId')) if row['provider']==selection.get('providerId') and row['id']==selection.get('modelId')),None)
    if model is None:raise ModelError(404,'model_unavailable','所选模型已不可用')
    messages=copy.deepcopy(params.get('messages') or [{'role':'user','content':params.get('prompt','')}])
    if params.get('prompt') and params.get('messages'):messages.append({'role':'user','content':params['prompt']})
    if not messages or any(not isinstance(row.get('content'),str) for row in messages) or (sampling is None and len(json.dumps(messages,ensure_ascii=False).encode())>4*1024*1024):
        raise ModelError(400,'invalid_text_request','文本消息为空、格式错误或超过容量')
    options=copy.deepcopy(selection.get('options') or {})
    if not isinstance(options,dict):raise ModelError(400,'invalid_model','模型选项格式无效')
    if sampling is not None:options=sampling.options(model,options)
    maximum=params.get('maxOutputTokens',options.get('maxOutputTokens',model.get('maxOutputTokens')))
    request_id=params.get('requestId') or params.get('operationId') or 'text:'+uuid4().hex
    request={'requestId':request_id,'model':model['id'],'effort':options.get('reasoningLevel',model.get('defaultEffort')),
             # begin validates capacity and freezes the selected authority. The
             # complete original message/tool wire replaces this binding view.
             'messages':[{'role':row['role'] if row['role']!='tool' else 'user','content':row['content']} for row in messages]}
    if maximum is not None:request['maxOutputTokens']=maximum
    arguments={'route':lambda _model:'model'}
    if hasattr(bridge,'for_account'):arguments['provider']=model['provider']
    active,payload=bridge.begin(request,**arguments);active.native_owner=server
    try:
        protocol=getattr(active,'model_api_type',None) or 'openai-chat-completions'
        path,body=wire_body(protocol,model['id'],messages,params.get('tools') or [],maximum)
        if sampling is not None:
            sampling.bind(active,request,payload,bridge)
            sampling.project(protocol,body)
        frozen=getattr(active,'model_bridge',bridge)
        if hasattr(frozen,'map_payload'):body=frozen.map_payload(body,active)
        elif payload.get('reasoning_effort'):
            if path==CHAT:body['reasoning_effort']=payload['reasoning_effort']
        turn=Round(path.split('?')[0])
        # request_path includes the original Google alt=sse query.
        turn.path=path
        for _frame in request_stream(bridge,active,body,turn):pass
        if not turn.finished:raise ModelError(502,'model_generation_incomplete','模型连接未返回完成确认')
        if turn.incomplete and turn.parts:raise ModelError(502,'partial_tool_call','模型输出上限截断了结构化工具调用，未执行或伪造完整调用')
        calls=turn.calls() if not turn.incomplete else []
        result={'text':turn.text,'selection':selection,'finishReason':turn.finish_reason or ('tool_calls' if calls else 'stop')}
        if calls:
            try:result['toolCalls']=[{'id':call['id'],'name':call['name'],'input':json.loads(call['arguments'])} for call in calls]
            except ValueError as error:raise ModelError(502,'invalid_tool_arguments','模型返回了未完成的结构化工具参数') from error
        if turn.raw_usage or turn.usage:result['usage']=normalize(turn.raw_usage or turn.usage,path.split('?')[0])
        return result
    finally:bridge.finish(request_id,active)
