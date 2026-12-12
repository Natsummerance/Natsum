#!/usr/bin/env python3
"""Loop's native Runtime protocol, including real workspace, session and approvals."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import queue
import time
from urllib.parse import urlsplit
ROOT = Path(__file__).resolve().parents[2]
LOOP = ROOT / 'runtime/deps/loop' / ('loop-aarch64-apple-darwin/loop' if sys.platform == 'darwin' else 'loop-x86_64-unknown-linux-gnu/loop')

_request_id=None
_turn_cancelled=False
_visible_text=''
_origins={}
_output_lock=threading.Lock()
def emit(kind, **fields):
    global _origins,_visible_text
    if _turn_cancelled and kind in ('done','error'):kind='done';fields['cancelled']=True
    keys=[fields.get('id'),fields.get('params',{}).get('turn_id'),fields.get('params',{}).get('update',{}).get('tool_call_id')]
    origin=next((_origins[k] for k in keys if k in _origins),_request_id)
    if kind=='text' and origin==_request_id:_visible_text+=fields.get('text','')
    for key in keys:
        if key and origin:_origins.setdefault(key,origin)
    with _output_lock:print(json.dumps({'kind': kind, **fields,**({'requestId':origin} if origin else {})}, ensure_ascii=False), flush=True)

def _visible_messages(data):
    return [m for m in data['messages'] if m.get('role') in ('user','assistant') and isinstance(m.get('content'),str)]
def _fingerprint(message):
    return hashlib.sha256((message['role']+'\0'+message['content']).encode()).hexdigest()
def visible_prompt(data,fresh,state):
    last=data['messages'][-1]['content'];prior=_visible_messages({'messages':data['messages'][:-1]})
    seen=state.get('visibleFingerprints',[]);hashes=[_fingerprint(m) for m in prior]
    end=-1;length=0;seen_end=-1
    if not fresh:
        for i in range(len(hashes)):
            for j in range(len(seen)):
                n=0
                while i-n>=0 and j-n>=0 and hashes[i-n]==seen[j-n]:n+=1
                if n>length or n==length and n>0 and j>seen_end:end=i;length=n;seen_end=j
    unseen=prior if fresh else prior[end+1:]
    return ('Visible chat context supplied by the user (context only; do not repeat prior operations):\n'+'\n\n'.join(m['role']+': '+m['content'] for m in unseen)+'\n\nCurrent user request:\n'+last) if unseen else last

def run(data):
    global _request_id,_turn_cancelled,_visible_text
    actor=os.environ.get('NATSUM_NATIVE_ACTOR')=='1'
    _request_id=data.get('requestId')
    runtime = data.get('runtime') or {}
    if runtime.get('modelApiType') not in (None,'openai-chat-completions'):
        raise ValueError('Loop custom-provider protocol adapter is incomplete for '+str(runtime['modelApiType'])+'; no protocol fallback was used')
    profile = Path(runtime.get('profile') or os.environ.get('NATSUM_NATIVE_PROFILE') or tempfile.mkdtemp(prefix='natsum-loop-'))
    workspace = Path(runtime.get('workspace') or os.getcwd()).resolve(strict=True)
    profile.mkdir(parents=True, exist_ok=True, mode=0o700)
    agent = profile / 'agent'
    agent.mkdir(exist_ok=True)
    base, key = os.environ.get('NATSUM_OPENAI_BASE_URL', ''), os.environ.get('NATSUM_OPENAI_API_KEY', '')
    parsed = urlsplit(base)
    if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or parsed.path != '/v1' or not parsed.port or not key:
        raise ValueError('Invalid Natsum relay')
    # DSH-style mapping: the mode is the policy. Without approval prompts,
    # workspace-write runs edits and commands silently (accept-edits only asks
    # for commands, which would pop a dialog for every command).
    if runtime.get('planMode'):
        permission = 'plan'
    elif runtime.get('permission') == 'danger-full-access':
        permission = 'full-access'
    elif runtime.get('permission') == 'workspace-write':
        permission = 'accept-edits' if runtime.get('approvalPrompts') else 'full-access'
    else:
        permission = 'read-only'
    settings = {'defaultThinkingLevel':data.get('reasoning_effort','high'), 'defaultProjectTrust':'always',
                'tracing':{'enabled':False}, 'providers':[{'id':'natsum','name':'Natsum','baseUrl':base}],
                'permissionMode':permission, 'compaction':{'enabled':True}}
    # 与其余内核一致：联网工具、内置浏览器与 Computer Use 都经 HTTP MCP 通道接入；
    # 服务缺席（无对应端点环境变量）时静默跳过，不阻断会话启动。
    if runtime.get('teamEnabled') is False:
        settings['toolPermissions']={'subagent':'deny'}
    settings['mcpServers']={name:{'url':os.environ[key]} for name,key in (('natsum_web','NATSUM_WEB_MCP_URL'),('natsum_host','NATSUM_KERNEL_MCP_URL'),('natsum_browser','NATSUM_BROWSER_MCP_URL'),('natsum_computer','NATSUM_COMPUTER_MCP_URL')) if os.environ.get(key)}
    (agent/'settings.json').write_text(json.dumps(settings))
    limits=data.get('limits') or {}
    (agent/'models.json').write_text(json.dumps({'providers':[{'id':'natsum','baseUrl':base,'apiKeyEnv':['NATSUM_OPENAI_API_KEY'],
      'models':[{'id':data['model'],'reasoning':True,'contextWindow':limits.get('contextWindow',262144),'maxTokens':data.get('max_tokens') or limits.get('maxOutputTokens',65536)}]}]}))
    state_file=profile/'session.json'
    state=json.loads(state_file.read_text()) if state_file.exists() else {}
    socket_dir=Path('/tmp')/('natsum-loop-'+str(os.getuid())+'-'+hashlib.sha256(str(profile).encode()).hexdigest()[:20])
    socket_dir.mkdir(mode=0o700,exist_ok=True)
    if socket_dir.is_symlink() or socket_dir.stat().st_uid!=os.getuid():raise ValueError('Unsafe Loop socket directory')
    sock_path=str(socket_dir/'runtime.sock')
    env={**os.environ,'HOME':str(profile),'LOOP_CODING_AGENT_DIR':str(agent),'NATSUM_OPENAI_API_KEY':key}
    proc=subprocess.Popen([str(LOOP),'--cwd',str(workspace),'--provider','natsum','--model',data['model'],'runtime','start','--socket',sock_path,'--permission-mode',permission],cwd=workspace,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
    sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    stream=None;session=None;sequence=0
    def send(value):sock.sendall((json.dumps({'jsonrpc':'2.0',**value})+'\n').encode())
    def interact(p):
        kind=p.get('kind')
        if kind=='permission':
            # DSH-style: without approval prompts the permission mode is the
            # policy; an in-policy request is answered silently, not popped.
            if not runtime.get('approvalPrompts'):
                opts=p.get('options',[])
                pick=next((o for o in opts if 'allow' in str(o.get('label','')).lower()
                           or 'allow' in str(o.get('native_id','')).lower()
                           or 'accept' in str(o.get('label','')).lower()), opts[0] if opts else None)
                if pick is not None:return {'outcome':'selected','native_id':pick['native_id']}
                return {'outcome':'rejected','reason':'Loop permission options are missing'}
            q={'id':'answer','question':(p.get('tool_call') or {}).get('title') or 'Loop permission',
               'options':[{'id':o['native_id'],'label':o['label']} for o in p.get('options',[])], 'allowFreeText':False}
        elif kind=='question':
            q={'id':'answer','question':p.get('prompt') or 'Loop question','allowFreeText':not p.get('choices'),
               'options':[{'id':o['native_id'],'label':o['label']} for o in p.get('choices',[])]}
        elif kind=='form':
            q={'id':'answer','question':(p.get('title') or 'Loop form')+'\n'+json.dumps(p.get('schema'),ensure_ascii=False), 'allowFreeText':True}
        else:return {'outcome':'rejected','reason':'Unsupported native interaction kind: '+str(kind)}
        conn=http.client.HTTPConnection('127.0.0.1',parsed.port,timeout=1900)
        try:
            conn.request('POST','/native/question',json.dumps({'requestId':_request_id,'questions':[q],'native':p}).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+key})
            response=conn.getresponse()
            if response.status!=200:return {'outcome':'cancelled'}
            result=json.loads(response.read())
        finally:conn.close()
        if result.get('cancelled'):return {'outcome':'cancelled'}
        value=result['answers']['answer']
        if kind=='permission' or p.get('choices'):return {'outcome':'selected','native_id':value}
        if kind=='form':value=json.loads(value)
        return {'outcome':'answered','value':value}
    def event(method,p):
        emit('native',executor='loop',method=method,params=p)
        if method!='session/update' or p.get('origin')=='replay':return
        u=p.get('update') or {};kind=u.get('type');content=u.get('content') or {}
        if kind=='message_chunk' and u.get('role')=='agent' and content.get('type')=='text':emit('text',text=content['text'])
        elif kind=='thought_chunk' and content.get('type')=='text':emit('reasoning',text=content['text'])
        elif kind=='usage':
            # The Runtime protocol reports usage as a session update; keep the
            # standalone bridge's mapping and its "never invent usage" rule —
            # Loop's total_tokens is the context size, not a sum.
            converted={target:u[source] for source,target in (('input_tokens','prompt_tokens'),('output_tokens','completion_tokens'),('total_tokens','total_tokens')) if source in u}
            if converted:emit('usage',usage=converted)
        elif kind in ('tool_call','tool_call_update','tool_call_preparing'):
            call_id=u.get('tool_call_id') or u.get('id')
            if not call_id:return
            name=u.get('name') or (u.get('title') if kind!='tool_call_update' else None) or 'native_tool'
            state={'completed':'succeeded','failed':'failed','cancelled':'cancelled'}.get(u.get('status'),'running')
            args=u.get('raw_input',u.get('rawInput',u.get('input',u.get('arguments'))))
            stamp={'ended' if state!='running' else 'started':int(time.time()*1000)}
            emit('tool',id=call_id,name=name,summary=u.get('title') or name,state=state,
                 result=json.dumps(u.get('content',[]),ensure_ascii=False),**stamp,**({'input':args} if args is not None else {}))
    pending={};rpc_lock=threading.Lock();send_lock=threading.Lock();input_queue=queue.Queue();stopped=threading.Event()
    original_send=send
    def send(frame):
        with send_lock:original_send(frame)
    def reader():
        try:
            while not stopped.is_set():
                raw=stream.readline()
                if not raw:raise ValueError('Loop Runtime disconnected')
                frame=json.loads(raw)
                if frame.get('method'):
                    if frame.get('id') is not None:
                        def respond(frame=frame):
                            try:
                                if frame['method']!='host/interact':raise ValueError('Unsupported host method')
                                send({'id':frame['id'],'result':interact(frame.get('params') or {})})
                            except Exception:send({'id':frame['id'],'error':{'code':-32603,'message':'Native host interaction failed'}})
                        threading.Thread(target=respond,daemon=True).start()
                    else:event(frame['method'],frame.get('params') or {})
                else:
                    with rpc_lock:slot=pending.get(frame.get('id'))
                    if slot:slot.put(frame)
        except (OSError,ValueError):
            with rpc_lock:
                for slot in pending.values():slot.put({'error':{'message':'Loop Runtime disconnected'}})
    def rpc(method,params):
        nonlocal sequence
        slot=queue.Queue()
        with rpc_lock:sequence+=1;request_id=sequence;pending[request_id]=slot
        try:
            send({'id':request_id,'method':method,'params':params})
            frame=slot.get()
            if frame.get('error'):raise ValueError(frame['error'].get('message','Loop Runtime request failed'))
            return frame.get('result')
        finally:
            with rpc_lock:pending.pop(request_id,None)
    def input_reader():
        global _turn_cancelled
        try:
            for line in sys.stdin:
                item=json.loads(line)
                if item.get('kind')=='cancel':
                    _turn_cancelled=True
                    if session:send({'method':'session/cancel','params':{'session':session}})
                elif item.get('kind')=='shutdown':break
                elif item.get('kind')=='native_request':
                    def control(item=item):
                        try:
                            if item.get('method') in ('initialize','session/new','session/load','session/prompt','session/compact'):
                                raise ValueError('Use the owned native turn API for this operation')
                            result=rpc(item['method'],item.get('params') or {})
                            emit('native_response',id=item.get('id'),result=result)
                        except (OSError,ValueError,KeyError,TypeError) as error:
                            emit('native_response',id=item.get('id'),error={'message':str(error)})
                    threading.Thread(target=control,daemon=True).start()
                else:input_queue.put(item)
        finally:
            input_queue.put(None)
            if session:
                try:send({'method':'session/cancel','params':{'session':session}})
                except OSError:pass
    previous={}
    def cancel(signum,frame):
        if session:
            try:send({'method':'session/cancel','params':{'session':session}})
            except OSError:pass
        raise SystemExit(128+signum)
    try:
        for _ in range(200):
            try:sock.connect(sock_path);break
            except (FileNotFoundError,ConnectionRefusedError):
                if proc.poll() is not None:raise ValueError('Loop Runtime startup failed: '+proc.stderr.read().decode(errors='replace')[-1200:])
                time.sleep(.05)
        else:raise ValueError('Loop Runtime startup timed out')
        stream=sock.makefile('rb')
        threading.Thread(target=reader,daemon=True).start()
        initial=rpc('initialize',{'protocol_version':1,'client_info':{'name':'Natsum','version':'0.2.0'},'client_capabilities':{}})
        system='\n\n'.join(m['content'] for m in data['messages'] if m['role']=='system')
        spec={'cwd':str(workspace),'options':{'provider':'natsum','model':data['model'],'permission_mode':permission,'append_system_prompt':system}}
        if state.get('session'):
            ref={**state['session'],'instance':initial['instance']}
            session=rpc('session/load',{'session':ref,'spec':spec})
        else:session=rpc('session/new',spec)
        stage=state_file.with_suffix('.tmp');stage.write_text(json.dumps({'session':session,'sessionId':session['native_id']}));os.chmod(stage,0o600);stage.replace(state_file)
        emit('native_session',sessionId=session['native_id'])
        for sig in (signal.SIGTERM,signal.SIGINT):previous[sig]=signal.signal(sig,cancel)
        if actor:
            threading.Thread(target=input_reader,daemon=True).start()
            def observe():
                while not stopped.wait(.5):
                    try:
                        status=rpc('runtime/status',{});busy=status.get('busy',0)
                        emit('background',scope='actor',active=bool(busy),count=int(busy) if isinstance(busy,(bool,int)) else None)
                    except (OSError,ValueError):return
            threading.Thread(target=observe,daemon=True).start()
        fresh=not state.get('session')
        while data is not None:
            _request_id=data.get('requestId');_turn_cancelled=False;_visible_text='';used_prompt=False
            try:
                prompt=data['messages'][-1]['content']
                if data.get('runtime',{}).get('operation')=='initialize':
                    pass
                elif prompt.strip()=='/compact' or prompt.strip().startswith('/compact '):
                    report=rpc('session/compact',{'session':session,'instructions':prompt.strip()[8:].strip() or None})
                    emit('native',executor='loop',operation='compact',result=report)
                    emit('text',text='Loop 原生上下文压缩已完成。')
                else:
                    prompt=visible_prompt(data,fresh,state);used_prompt=True
                    result=rpc('session/prompt',{'session':session,'content':[{'type':'text','text':prompt}]})
                    if result.get('stop')!='end_turn':raise ValueError('Loop stopped: '+str(result.get('stop')))
                    if not actor:
                        idle=0
                        while idle<3:
                            status=rpc('runtime/status',{});idle=idle+1 if not status.get('busy') else 0
                            if idle<3:time.sleep(.2)
                emit('done');fresh=False
            except (ValueError,OSError,KeyError,TypeError) as error:
                if not actor:raise
                emit('error',message=str(error))
            if used_prompt:
                state=json.loads(state_file.read_text());messages=_visible_messages(data)
                if _visible_text:messages.append({'role':'assistant','content':_visible_text})
                state['visibleFingerprints']=[_fingerprint(m) for m in messages][-128:]
                stage=state_file.with_suffix('.tmp');stage.write_text(json.dumps(state));os.chmod(stage,0o600);stage.replace(state_file)
            if not actor:break
            emit('actor_ready');data=input_queue.get()
    finally:
        stopped.set()
        for sig,handler in previous.items():signal.signal(sig,handler)
        try:sock.shutdown(socket.SHUT_RDWR)
        except OSError:pass
        if stream:stream.close()
        sock.close()
        proc.terminate()
        try:proc.wait(timeout=3)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
        try:Path(sock_path).unlink()
        except FileNotFoundError:pass
        try:socket_dir.rmdir()
        except OSError:pass

def main():
    if sys.argv[1:]==['--help']:
        print('Natsum Loop native Runtime JSONL bridge');return 0
    try:run(json.loads(sys.stdin.readline()));return 0
    except (ValueError,OSError,KeyError,TypeError) as error:emit('error',message=str(error));return 1
if __name__=='__main__':raise SystemExit(main())
