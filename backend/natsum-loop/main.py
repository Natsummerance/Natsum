#!/usr/bin/env python3
"""Loop's native Runtime protocol, including real workspace, session and approvals."""
import hashlib
import http.client
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import sqlite3
import stat
import subprocess
import sys
import tempfile
import threading
import queue
import time
from urllib.parse import urlsplit
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'backend/natsum-service'))
from host_platform import EXE, LOOP_TRIPLE, WINDOWS, node_executable
if WINDOWS:
    # Bundled Python also starts in isolated mode without the script path.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from win_runtime import prepare_runtime_files
LOOP = ROOT / 'runtime/deps/loop' / f'loop-{LOOP_TRIPLE}' / ('loop' + EXE)


def windows_prefix(profile, workspace, permission, env):
    raw = env.pop('NATSUM_WINDOWS_SANDBOX_PREFIX', None)
    if env.get('NATSUM_WORKSPACE_SANDBOX') != '1':
        if raw is not None:
            raise ValueError('Loop 沙盒启动凭证无效')
        return []
    try:
        prefix = json.loads(raw)
        if (not isinstance(prefix, list) or len(prefix) != 4 or not all(isinstance(i,str) for i in prefix)
                or Path(prefix[0]) != Path(node_executable(path=env.get('PATH')))
                or Path(prefix[1]) != ROOT/'backend/natsum-dsh/sandbox-runner.mjs'
                or prefix[2] != 'run'):
            raise ValueError
        lease = json.loads(prefix[3])
        private = Path(env['TMPDIR']).resolve(strict=True)
        home = Path(env['NATSUM_NATIVE_PROFILE']).resolve(strict=True)
        expected = {home,private}
        if permission in ('accept-edits','ask'):
            expected.add(workspace)
        if (profile.resolve(strict=True) != home or Path(lease['id']) != private
                or set(map(Path,lease['roots'])) != expected):
            raise ValueError
        return prefix
    except (KeyError,TypeError,ValueError,OSError,RuntimeError):
        raise ValueError('Loop 沙盒启动凭证无效') from None


def private_entry(path, *, directory=False):
    try:
        info=path.lstat()
    except FileNotFoundError:
        return
    if (getattr(info,'st_file_attributes',0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or
            not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink==1)):
        raise ValueError('Loop 配置不允许使用链接')


def save_private(path, data):
    """Never truncate a pre-existing hard link or a redirected temporary file."""
    private_entry(path.parent,directory=True)
    private_entry(path)
    stream=tempfile.NamedTemporaryFile('w',encoding='utf-8',dir=path.parent,delete=False)
    stage=Path(stream.name)
    try:
        with stream:
            json.dump(data,stream)
        stage.replace(path)
    except BaseException:
        stage.unlink(missing_ok=True)
        raise


def startup_error(stage, error):
    code=getattr(error,'winerror',None) or error.errno
    return ValueError('Loop '+stage+'失败'+('（OS '+str(code)+'）' if isinstance(code,int) else ''))


def runtime_failure(method, transport, status, tail):
    """Report the failed RPC and known native diagnostics without leaking stderr."""
    if not isinstance(method, str) or not re.fullmatch(r'[a-z][a-z_]{0,24}(?:/[a-z_]{1,32})?', method):
        method = 'RPC'
    details = bytes(tail).decode('utf-8', errors='replace').lower()
    reasons = (
        ('runtime files must be private', '运行目录所有者或权限不匹配'),
        ('runtime lock and pid files must be regular files', '运行目录所有者或权限不匹配'),
        ('shutdown signal handlers', '无法注册控制台关闭事件'),
        ('already owns the session database', '会话数据库正在使用'),
        ('runtime is already running', '当前配置已有运行实例'),
        ('could not take the runtime lock', '无法锁定运行目录'),
        ('could not open the event log', '无法打开事件日志'),
        ('could not start the runtime', '会话存储初始化失败'),
        ('unable to open database file', '无法打开会话数据库'),
        ('database is locked', '会话数据库正在使用'),
        ('access is denied', '访问被拒绝'),
        ('permission denied', '访问被拒绝'),
        ('panicked at', '内核异常退出'),
        ('stack overflow', '内核栈空间不足'),
    )
    parts = [method, next((text for marker,text in reasons if marker in details), transport)]
    match = re.search(r'\bos error (\d{1,10})\b', details)
    if match:
        parts.append('OS '+match[1])
    if status is not None:
        code = f'0x{status & 0xffffffff:08X}' if WINDOWS and (status<0 or status>=0x80000000) else str(status)
        parts.append('退出码 '+code)
    return 'Loop 连接中断（'+'，'.join(parts)+'）'


_request_id=None
_turn_cancelled=False
_visible_text=''
_origins={}
_output_lock=threading.Lock()
def emit(kind, **fields):
    global _origins,_visible_text
    keys=[fields.get('id'),fields.get('params',{}).get('turn_id'),fields.get('params',{}).get('update',{}).get('tool_call_id')]
    origin=next((_origins[k] for k in keys if k in _origins),_request_id)
    if _turn_cancelled and origin==_request_id and kind in ('done','error'):kind='done';fields['cancelled']=True
    if kind=='text' and origin==_request_id:_visible_text+=fields.get('text','')
    for key in keys:
        if key and origin:_origins.setdefault(key,origin)
    with _output_lock:print(json.dumps({'kind': kind, **fields,**({'requestId':origin} if origin else {})}, ensure_ascii=False), flush=True)

def _visible_messages(data):
    return [m for m in data['messages'] if m.get('role') in ('user','assistant') and isinstance(m.get('content'),str)]
def _fingerprint(message):
    return hashlib.sha256((message['role']+'\0'+message['content']).encode()).hexdigest()
def visible_prior(data,state):
    prior=_visible_messages({'messages':data['messages'][:-1]})
    # /trust 与纯技能激活没有模型轮次。只跳过本会话已实际执行的成对
    # 指令和回执，不按命令前缀删用户消息，也不能吞掉前面外部内核的历史。
    controls={tuple(pair) for pair in state.get('localControlPairs',[])}
    if not controls:return prior
    kept=[];i=0
    while i<len(prior):
        if (prior[i]['role']=='user' and i+1<len(prior) and prior[i+1]['role']=='assistant'
            and (_fingerprint(prior[i]),_fingerprint(prior[i+1])) in controls):
            i+=2
        else:kept.append(prior[i]);i+=1
    return kept
def visible_prompt(data,fresh,state,last=None):
    if last is None:last=data['messages'][-1]['content']
    prior=visible_prior(data,state)
    seen=[] if fresh else state.get('visibleFingerprints',[])[-128:]
    match=[0]*(len(seen)+1);end=-1;length=0;seen_end=-1;last_user=-1
    for i,row in enumerate(prior):
        digest=_fingerprint(row)
        if row['role']=='user':last_user=i
        for j in range(len(seen)-1,-1,-1):
            n=match[j+1]=match[j]+1 if digest==seen[j] else 0
            # 与 JS 六内核相同，单独重复的回答不能覆盖前面的新问题。
            if not n or i>=n and last_user<=i-n:continue
            if n>length or n==length and j>seen_end:end=i;length=n;seen_end=j
    prefix=seen if not prior else seen[:max(0,seen_end-end)]
    unseen=prior[end+1:]
    text=('Visible chat context supplied by the user (context only; do not repeat prior operations):\n'+'\n\n'.join(m['role']+': '+m['content'] for m in unseen)+'\n\nCurrent user request:\n'+last) if unseen else last
    return text,prefix

def template_args(text):
    """与 Loop CLI parse_command_args 对齐。引号用于分组，反斜线保持原值。"""
    args=[];current=[];quote=None
    for ch in text:
        if quote:
            if ch==quote:quote=None
            else:current.append(ch)
        elif ch in ('"',"'"):quote=ch
        elif ch.isspace():
            if current:args.append(''.join(current));current=[]
        else:current.append(ch)
    if current:args.append(''.join(current))
    return args

RESERVED={'compact','compress','plan','goal','target','workflow','review','trust','export'}

def static_project_resources(workspace):
    """在受限进程中仍交由 Loop 原生解析已授信的纯文本模板与技能。"""
    def local(path):
        return path.is_dir() and not path.is_symlink() and path.resolve().is_relative_to(workspace)
    def regular(path):
        return path.is_file() and not path.is_symlink() and path.stat().st_nlink==1
    def static_skill(root):
        # 对齐 Loop tool_lock::skill_runs_code，逐个技能判断，避免一个带脚本
        # 的技能连带隐藏同级其他纯文本技能。
        for count,item in enumerate(root.rglob('*'),1):
            if count>500 or item.is_symlink():return False
            if item.is_dir():
                if len(item.relative_to(root).parts)>=6:return False
            elif not regular(item) or item.suffix.lower() not in ('.md','.markdown','.txt'):return False
        return True
    prompts=workspace/'.loop/prompts'
    templates=[str(prompts)] if local(prompts) and all(regular(p) for p in prompts.glob('*.md')) else []
    skills=[]
    for folder in ('.loop/skills','.agents/skills','.claude/skills'):
        root=workspace/folder
        if not local(root):continue
        for skill in root.rglob('SKILL.md'):
            if regular(skill) and static_skill(skill.parent):skills.append(str(skill.parent))
    return {'prompts':templates,'skills':skills}

def content_text(content):
    return '\n'.join(row['content']['text'] for row in content or []
                     if isinstance(row,dict) and row.get('type')=='content' and
                     isinstance(row.get('content'),dict) and row['content'].get('type')=='text')

def loop_form(request,ask):
    """Loop 原生平铺表单采用逐字段展示。原生值和显示文字分开，取消时不提交。"""
    schema=request.get('schema') or {}
    properties=schema.get('properties') or {}
    required=set(schema.get('required') or [])
    title=request.get('title') or schema.get('title') or 'Loop'
    questions=[];skips={};content={}
    for name,field in properties.items():
        kind=field.get('type','string')
        if (field.get('isSecret') or field.get('writeOnly') or field.get('format')=='password'
            or kind=='string' and not field.get('enum') and not field.get('oneOf') and
            name.lower().replace('_','').replace('-','') in ('password','passphrase','apikey','clientsecret','accesstoken','privatekey','密码','私钥')):
            return {'outcome':'rejected','reason':'请在原生服务的安全认证页面输入凭据'}
        item=field.get('items') or {} if kind=='array' else field
        options=[];labels=item.get('enumNames') or []
        for i,value in enumerate(item.get('oneOf') or item.get('anyOf') or item.get('enum') or []):
            if isinstance(value,dict):
                label=value.get('title') or value['const'];value=value['const']
            else:label=labels[i] if i<len(labels) else value
            options.append({'id':str(value),'label':str(label)})
        if kind=='boolean':options=[{'id':'true','label':'是'},{'id':'false','label':'否'}]
        if name not in required and options:
            key='__skip__'
            while any(row['id']==key for row in options):key+='_'
            skips[name]=key;options.append({'id':key,'label':'跳过'})
        questions.append({'id':name,'header':title,'question':field.get('title') or name,
                          'detail':field.get('description'),'options':options,'multiple':kind=='array',
                          'allowFreeText':not options})
    if not questions:
        answers=ask([{'id':'decision','question':title,'allowFreeText':False,
                      'options':[{'id':'accept','label':'确认'},{'id':'decline','label':'拒绝'}]}])
        if answers is None:return {'outcome':'cancelled'}
        if answers.get('decision')!='accept':return {'outcome':'selected','native_id':'decline'}
    for start in range(0,len(questions),32):
        rows=questions[start:start+32]
        answers=ask(rows)
        if answers is None:return {'outcome':'cancelled'}
        for row in rows:
            name=row['id'];field=properties[name];kind=field.get('type','string')
            value=answers.get(name)
            values=value if isinstance(value,list) else [value]
            if name not in required and (not values or len(values)==1 and values[0] in (None,'',skips.get(name))):
                if 'default' in field:content[name]=field['default']
                continue
            options={o['id'] for o in row['options']}
            if (not values and name in required or any(not isinstance(v,str) or v==skips.get(name) or
                options and v not in options for v in values) or kind!='array' and len(values)!=1):
                return {'outcome':'rejected','reason':'无效的表单字段 '+name}
            try:
                if kind=='array':
                    if not options and isinstance(value,str):values=[v.strip() for v in value.split(',') if v.strip()]
                    if not field.get('minItems',0)<=len(values)<=field.get('maxItems',math.inf):raise ValueError
                    content[name]=values
                elif kind=='boolean':content[name]=values[0]=='true'
                elif kind in ('integer','number'):
                    number=(int if kind=='integer' else float)(values[0])
                    if not math.isfinite(number) or not field.get('minimum',-math.inf)<=number<=field.get('maximum',math.inf):raise ValueError
                    content[name]=number
                else:
                    if not field.get('minLength',0)<=len(values[0])<=field.get('maxLength',math.inf):raise ValueError
                    content[name]=values[0]
            except (OverflowError,ValueError):
                return {'outcome':'rejected','reason':'字段格式或范围无效 '+name}
    return {'outcome':'answered','value':content}

def child_updates(agent,trace):
    """Read only this Runtime generation's child, even after Loop unloads it.

    session/transcript requires a live session. Loop 0.7.1 closes the child
    before delivering its tool result. Its event log retains the parent launch,
    child owner and native updates; no session/load or synthetic session.
    """
    if trace.get('ambiguous'):return None
    filename=agent/'events.db'
    if not filename.is_file() or filename.is_symlink() or agent.is_symlink():return None
    parent,gen=trace['parent'],trace['generation']
    db=None
    try:
        db=sqlite3.connect(filename.absolute().as_uri()+'?mode=ro',uri=True,timeout=.1)
        db.execute('PRAGMA query_only=ON')
        db.execute('BEGIN')
        if 'child' not in trace:
            begin=db.execute("""SELECT global_seq,payload FROM events WHERE tenant='local' AND generation=?
                AND session_key=? AND kind='update' AND session_seq=?""",(gen,parent,trace['seq'])).fetchone()
            if not begin:return None
            start=json.loads(begin[1])['event']['payload']['update']
            if (start.get('id')!=trace['id'] or start.get('type')!='tool_call' or start.get('name')!='subagent'
                    or start.get('raw_input',{}).get('task')!=trace['task']):return None
            # 仅在当前父调用之后寻找直接派生出的目标。并发重复任务、其他
            # Runtime 代次或缺少双向父子记录时不能仅凭标题分配子会话。
            matches=[]
            for seq,raw in db.execute("""SELECT global_seq,payload FROM events WHERE tenant='local'
                    AND generation=? AND session_key=? AND kind='subagent_started' AND global_seq>?""",
                    (gen,parent,begin[0])):
                launch=json.loads(raw)['event']['payload']
                child=launch.get('child')
                if (not child or child==parent or launch.get('depth')!=1 or launch.get('task')!=trace['task']):continue
                opened=db.execute("""SELECT payload FROM events WHERE tenant='local' AND generation=?
                    AND session_key=? AND kind='session_opened' AND global_seq>? AND global_seq<?""",
                    (gen,child,begin[0],seq)).fetchone()
                if opened and json.loads(opened[0])['event']['payload'].get('parent')==parent:
                    matches.append((child,seq))
            if len(matches)!=1:return None
            trace['child'],trace['after']=matches[0]
        child=trace['child']
        for seq,at,raw in db.execute("""SELECT global_seq,ts_ms,payload FROM events WHERE tenant='local'
                AND generation=? AND session_key=? AND kind='update' AND global_seq>? ORDER BY global_seq""",
                (gen,child,trace['after'])):
            event=json.loads(raw)['event']['payload']
            update=event.get('update') or {}
            if (event.get('session')==child and event.get('origin')=='live' and
                    (update.get('type') in ('tool_call','tool_call_update','thought_chunk')
                     or update.get('type')=='message_chunk' and update.get('role')=='agent')):
                emit('native',executor='loop',method='session/subagentUpdate',params={
                    'childSessionId':child,'parentSessionId':parent,'toolCallId':trace['id'],
                    'atMs':at,'seq':event['seq'],'turnId':event.get('turn'),'update':update})
            trace['after']=seq
        return child
    except (OSError,sqlite3.Error,ValueError,KeyError,TypeError,AttributeError):
        # A locked or incompatible log must never abort the parent turn.
        return trace.get('child')
    finally:
        if db:db.close()


def permission_mode(runtime):
    if runtime.get('planMode'):
        return 'plan'
    if runtime.get('permission') == 'danger-full-access':
        return 'full-access'
    if runtime.get('permission') == 'workspace-write':
        return 'accept-edits'
    if runtime.get('manualApproval') is True and runtime.get('permission')=='read-only' and not runtime.get('parentWorkflowSession'):
        return 'ask'
    return 'read-only'


def workspace_target(workspace, target):
    """Loop may recognize a parent Git root. Preserve the selected project."""
    if not isinstance(target,str) or not target.strip() or '\0' in target or target.startswith('~'):
        return False
    try:
        path=Path(target)
        if '..' in path.parts:
            return False
        if WINDOWS and (target.startswith(('\\','/')) or path.drive and not path.is_absolute()
                        or any(os.path.isreserved(p) if hasattr(os.path,'isreserved') else
                               ':' in p or p.endswith((' ','.')) or Path(p).is_reserved()
                               for p in path.parts if p!=path.anchor)):
            return False
        resolved=(workspace/path).resolve()
        if resolved==workspace or not resolved.is_relative_to(workspace):
            return False
        if resolved.is_file() and resolved.stat().st_nlink>1:
            return False
        return not resolved.is_dir()
    except (OSError,ValueError,RuntimeError):
        return False


def sync_permission(rpc, session, permission, *, opening):
    # Loop 恢复时优先使用账本记录。启动参数不能覆盖旧的 full-access 或 plan。
    state=rpc('session/permission_mode',{'session':session})
    # 原生批准计划会回到进入前的权限。计划进程始终先以只读为返回值，
    # 下个回合的实际权限由宿主重新授予，不能继承旧内核的写权限。
    modes=('read-only','plan') if permission=='plan' and (opening or state.get('mode')!='plan') else (permission,)
    for mode in modes:
        if state.get('pending'):
            raise ValueError('Loop 正在切换权限，请稍后重试')
        if state.get('mode')==mode:
            continue
        state=rpc('session/permission_mode',{'session':session,'mode':mode,'expected_revision':state['revision']})
        if state.get('pending') or state.get('mode')!=mode:
            raise ValueError('Loop 未应用本轮权限，任务未提交')


def run(data):
    global _request_id,_turn_cancelled,_visible_text
    actor=os.environ.get('NATSUM_NATIVE_ACTOR')=='1'
    _request_id=data.get('requestId')
    runtime = data.get('runtime') or {}
    if runtime.get('modelApiType') not in (None,'openai-chat-completions'):
        raise ValueError('Loop custom-provider protocol adapter is incomplete for '+str(runtime['modelApiType'])+'; no protocol fallback was used')
    profile = Path(runtime.get('profile') or os.environ.get('NATSUM_NATIVE_PROFILE') or tempfile.mkdtemp(prefix='natsum-loop-'))
    workspace = Path(runtime.get('workspace') or os.getcwd()).resolve(strict=True)
    requested=permission_mode(runtime)
    prefix=windows_prefix(profile,workspace,requested,os.environ) if WINDOWS else []
    agent = profile / 'agent'
    try:
        private_entry(profile,directory=True)
        profile.mkdir(parents=True, exist_ok=True, mode=0o700)
        private_entry(agent,directory=True)
        agent.mkdir(exist_ok=True)
    except OSError as error:
        raise startup_error('准备会话目录',error) from None
    base, key = os.environ.get('NATSUM_OPENAI_BASE_URL', ''), os.environ.get('NATSUM_OPENAI_API_KEY', '')
    parsed = urlsplit(base)
    if parsed.scheme != 'http' or parsed.hostname != '127.0.0.1' or parsed.path != '/v1' or not parsed.port or not key:
        raise ValueError('Invalid Natsum relay')
    # 工作区权限保留 Loop 的目录边界。关闭逐项编辑提示不等于授予 full-access。
    files_only=os.environ.get('NATSUM_FILE_TOOLS_ONLY')=='1'
    # In the absence of a filesystem sandbox the native accept-edits gate
    # can silently expand to a parent Git project. Ask our bridge every time.
    permission='ask' if files_only and requested=='accept-edits' else requested
    settings = {'defaultThinkingLevel':data.get('reasoning_effort','high'), 'defaultProjectTrust':'ask',
                'tracing':{'enabled':False}, 'providers':[{'id':'natsum','name':'Natsum','baseUrl':base}],
                'permissionMode':permission, 'compaction':{'enabled':True}}
    # 既有 workspace/trust 是整个 Loop 项目的授权。降权和 Pocket 访问
    # 时只隔离本次启动配置，sessions.db 仍由原生 Runtime 在原目录接管。
    store=agent/'trust.json'
    private_entry(store)
    isolated=None
    session_dir=agent
    if (permission!='full-access' or runtime.get('remoteClient') or runtime.get('parentWorkflowSession')) and store.is_file():
        saved=json.loads(store.read_text() or '{}')
        if saved.get('projects',{}).get(str(workspace)) is True:
            isolated=tempfile.TemporaryDirectory(prefix='guarded-loop-',dir=profile)
            agent=Path(isolated.name)
            settings.update(static_project_resources(workspace))
    if WINDOWS:
        try:
            prepare_runtime_files(agent, session_dir)
        except OSError as error:
            raise startup_error('准备运行锁',error) from None
    # 与其余内核一致：联网工具、内置浏览器与 Computer Use 都经 HTTP MCP 通道接入；
    # 服务缺席（无对应端点环境变量）时静默跳过，不阻断会话启动。
    if runtime.get('teamEnabled') is False:
        settings['toolPermissions']={'subagent':'deny'}
    if files_only:
        settings.setdefault('toolPermissions',{})['bash']='deny'
    settings['mcpServers']={name:{'url':os.environ[key]} for name,key in (('natsum_web','NATSUM_WEB_MCP_URL'),('natsum_host','NATSUM_KERNEL_MCP_URL'),('natsum_browser','NATSUM_BROWSER_MCP_URL'),('natsum_computer','NATSUM_COMPUTER_MCP_URL')) if os.environ.get(key)}
    limits=data.get('limits') or {}
    state_file=profile/'session.json'
    try:
        save_private(agent/'settings.json',settings)
        save_private(agent/'models.json',{'providers':[{'id':'natsum','baseUrl':base,'apiKeyEnv':['NATSUM_OPENAI_API_KEY'],
          'models':[{'id':data['model'],'reasoning':True,'contextWindow':limits.get('contextWindow',262144),'maxTokens':data.get('max_tokens') or limits.get('maxOutputTokens',65536)}]}]})
        private_entry(state_file)
        state=json.loads(state_file.read_text()) if state_file.exists() else {}
    except OSError as error:
        raise startup_error('准备本地配置',error) from None
    # Windows uses Loop Wire on inherited pipes. No listener, token or
    # filesystem socket is exposed to a second Windows user.
    sock_path='-'
    if not WINDOWS:
        socket_dir=Path(os.environ.get('NATSUM_LOOP_SOCKET_DIR') or
                        '/tmp/natsum-loop-'+str(os.getuid())+'-'+hashlib.sha256(str(profile).encode()).hexdigest()[:20])
        socket_dir.mkdir(mode=0o700,exist_ok=True)
        if socket_dir.is_symlink() or socket_dir.stat().st_uid!=os.getuid():raise ValueError('Unsafe Loop socket directory')
        sock_path=str(socket_dir/'runtime.sock')
    env={**os.environ,'HOME':str(profile),'LOOP_CODING_AGENT_DIR':str(agent),
         'LOOP_CODING_AGENT_SESSION_DIR':str(session_dir),'NATSUM_OPENAI_API_KEY':key}
    # Loop 构造本地 HTTP MCP 客户端时也初始化 TLS。精简 Linux 镜像
    # 可能没有根证书，优先尊重已有的系统配置，再使用随 Git 分发的证书。
    if sys.platform=='linux' and not env.get('SSL_CERT_FILE'):
        ca=ROOT/'runtime/deps/git/ssl/cacert.pem'
        if ca.is_file():
            import ssl
            if not ssl.create_default_context().cert_store_stats()['x509_ca']:
                env['SSL_CERT_FILE']=str(ca)
    # A project can be nested inside a larger Git checkout. The GUI grants
    # this directory only, even when Loop discovers a parent .git directory.
    if WINDOWS:
        env['NATSUM_LOOP_WORKSPACE']=str(workspace)
        env.pop('NATSUM_LOOP_POWERSHELL',None)
        if prefix:
            root=Path(os.environ.get('SYSTEMROOT',''))
            if not root.is_absolute():
                raise ValueError('Loop 无法定位 Windows 系统目录')
            env['NATSUM_LOOP_POWERSHELL']=str(root/'System32/WindowsPowerShell/v1.0/powershell.exe')
    io_mode=subprocess.PIPE if WINDOWS else subprocess.DEVNULL
    try:
        proc=subprocess.Popen([*prefix,str(LOOP),'--cwd',str(workspace),'--provider','natsum','--model',data['model'],
            'runtime','start','--socket',sock_path,'--permission-mode',permission],cwd=workspace,env=env,
            stdin=io_mode,stdout=io_mode,stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if WINDOWS else 0)
    except OSError as error:
        raise startup_error('启动原生运行时',error) from None
    # 长任务需持续排空 stderr，保留启动失败时的一小段信息即可。
    stderr_tail=bytearray()
    def drain_stderr():
        with proc.stderr as stream:
            while block:=stream.read1(8192):
                stderr_tail.extend(block)
                del stderr_tail[:-2400]
    drain=threading.Thread(target=drain_stderr,daemon=True);drain.start()
    sock=None if WINDOWS else socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
    stream=None;session=None;sequence=0
    def send(value):
        frame=(json.dumps({'jsonrpc':'2.0',**value})+'\n').encode()
        if sock is not None:sock.sendall(frame)
        else:
            proc.stdin.write(frame)
            proc.stdin.flush()
    tools={};children={};child_logs={};tool_lock=threading.RLock()
    def interact(p,owner):
        kind=p.get('kind')
        def ask(questions):
            conn=http.client.HTTPConnection('127.0.0.1',parsed.port,timeout=1900)
            try:
                conn.request('POST','/native/question',json.dumps({'requestId':owner,'questions':questions,'native':p}).encode(),{'Content-Type':'application/json','Authorization':'Bearer '+key})
                response=conn.getresponse()
                if response.status!=200:return None
                result=json.loads(response.read())
            finally:conn.close()
            return None if result.get('cancelled') else result.get('answers')
        if kind=='form':return loop_form(p,ask)
        plan=False
        if kind=='permission':
            call=p.get('tool_call') or {};options=p.get('options') or []
            if not options:return {'outcome':'rejected','reason':'Loop permission options are missing'}
            name=call.get('name');detail=content_text(call.get('content'))
            plan=call.get('kind')=='think' and any(o.get('native_id')=='accept' for o in options)
            if plan:
                # “批准并自动编辑”会在本轮内扩大权限，超出本次计划授权。
                options=[o for o in options if o.get('native_id') in ('accept','reject')]
                p={**p,'options':options}
            # approval-N 是交互 ID，只有唯一匹配时才将预览关联到实际的工具调用。
            matching=[(ident,row) for ident,row in tools.copy().items() if row.get('name')==name or plan and row.get('name')=='exit_plan']
            call_id,row=matching[0] if len(matching)==1 else (call.get('id') or p.get('id'),{})
            p={**p,'name':row.get('name') or name,'preview':{'rawInput':row.get('input') or call.get('raw_input'),'detail':detail},'callId':call_id}
            if p['name']=='bash' and files_only:
                return {'outcome':'rejected','reason':'Shell unavailable without a filesystem sandbox'}
            if not plan and permission in ('ask','accept-edits'):
                # 原生 accept-edits 默认仍询问每一条命令。只有工作区进程的文件
                # 写入边界已真正生效才自动回应，永不把本次确认升级为会话授权。
                options=[o for o in options if o.get('native_id') in ('accept','reject')]
                p={**p,'options':options}
                if (p['name']=='bash' and permission=='accept-edits'
                        and os.environ.get('NATSUM_WORKSPACE_SANDBOX')=='1'
                        and any(o['native_id']=='accept' for o in options)):
                    return {'outcome':'selected','native_id':'accept'}
            if permission!='full-access' and p['name'] in ('write','edit'):
                # Use the original tool arguments, never the path abbreviated in a
                # translated approval title. Ambiguous parallel calls fail closed.
                raw=p['preview']['rawInput']
                target=raw.get('path') if isinstance(raw,dict) else None
                allowed=permission in ('ask','accept-edits') and workspace_target(workspace,target)
                if not allowed:
                    if any(o.get('native_id')=='reject' for o in options):
                        return {'outcome':'selected','native_id':'reject'}
                    return {'outcome':'rejected','reason':'Outside the authorized Natsum workspace'}
                if files_only and requested=='accept-edits' and any(o.get('native_id')=='accept' for o in options):
                    return {'outcome':'selected','native_id':'accept'}
            q={'id':'decision','question':call.get('title') or name or 'Loop',
               'options':[{'id':o['native_id'],'label':o['label']} for o in options],
               'detail':detail,'allowFreeText':plan}
            if plan:q.update(header='计划',intent={'kind':'plan-review','approve':'accept','callId':call_id})
        elif kind=='question':
            q={'id':'answer','question':p.get('prompt') or 'Loop question','allowFreeText':not p.get('choices'),
               'options':[{'id':o['native_id'],'label':o['label']} for o in p.get('choices',[])]}
        elif kind=='url':
            url=urlsplit(p.get('url',''))
            if url.scheme not in ('https','http') or not url.hostname or url.username or url.password:
                return {'outcome':'rejected','reason':'Invalid interaction URL'}
            q={'id':'decision','question':p.get('purpose') or 'Loop','detail':p['url'],'allowFreeText':False,
               'options':[{'id':'open','label':'已打开'},{'id':'decline','label':'拒绝'}]}
        else:return {'outcome':'rejected','reason':'Unsupported native interaction kind: '+str(kind)}
        answers=ask([q])
        if answers is None:return {'outcome':'cancelled'}
        value=answers.get(q['id'])
        if q.get('options'):
            offered={o['id'] for o in q['options']}
            if value in offered:return {'outcome':'selected','native_id':value}
            if plan and 'reject' in offered and isinstance(value,str):
                return {'outcome':'selected','native_id':'reject','note':value}
            return {'outcome':'cancelled'}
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
            converted={target:u[source] for source,target in (('input_tokens','prompt_tokens'),('output_tokens','completion_tokens'),('total_tokens','total_tokens'),('cached_input_tokens','cached_tokens'),('cache_write_tokens','cache_write_tokens'),('reasoning_tokens','reasoning_tokens')) if source in u}
            if converted:emit('usage',scope='model-call',usage=converted)
        elif kind in ('tool_call','tool_call_update','tool_call_preparing'):
            call_id=u.get('tool_call_id') or u.get('id')
            if not call_id:return
            prior=tools.get(call_id,{})
            name=u.get('name') or prior.get('name') or (u.get('title') if kind!='tool_call_update' else None) or 'native_tool'
            state={'completed':'succeeded','failed':'failed','cancelled':'cancelled'}.get(u.get('status'),'running')
            args=u.get('raw_input',u.get('rawInput',u.get('input',u.get('arguments',prior.get('input')))))
            row={'name':name,'summary':u.get('title') or prior.get('summary') or name}
            # Loop completes the invocation even when its shell reports a
            # non-zero process exit. Keep the original wire update intact.
            output=u.get('raw_output')
            if name=='bash' and isinstance(output,dict) and type(output.get('exitCode')) is int:
                row['exitCode']=output['exitCode']
                if state=='succeeded' and row['exitCode']!=0:
                    state='failed'
            if 'started' in prior:row['started']=prior['started']
            elif state=='running':row['started']=int(time.time()*1000)
            if args is not None:row['input']=args
            if state=='running':
                with tool_lock:
                    tools[call_id]=row
                    if (name=='subagent' and kind=='tool_call' and isinstance(args,dict)
                            and args.get('task') and session and p.get('session')==session['native_id']):
                        trace={'id':call_id,'seq':p.get('seq'),'generation':p.get('generation'),
                               'parent':p['session'],'task':args['task']}
                        for other in child_logs.values():
                            if other['task']==trace['task']:
                                trace['ambiguous']=True
                                if not other.get('child'):other['ambiguous']=True
                        child_logs[call_id]=trace
            else:
                with tool_lock:
                    tools.pop(call_id,None)
                    child=children.pop(call_id,None)
                    trace=child_logs.pop(call_id,None)
                    if trace:
                        child_id=child_updates(agent,trace)
                        if child_id:row['childSessionId']=child_id
                if child:
                    row['childSessionId']=child['ref']['native_id']
                    if child.get('stopping') and state=='failed':state='cancelled'
                result=u.get('content') or []
                row.update(ended=int(time.time()*1000),result=content_text(result) if all(c.get('type')=='content' and (c.get('content') or {}).get('type')=='text' for c in result) else json.dumps(result,ensure_ascii=False))
            emit('tool',id=call_id,state=state,**row)
    pending={};rpc_lock=threading.Lock();send_lock=threading.Lock();input_queue=queue.Queue();stopped=threading.Event()
    # A stop can reach stdin before session/new or while a previous turn
    # persists its state. Only a submitted prompt may cancel the live session.
    turn_lock=threading.Lock();initialized=threading.Event()
    waiting={_request_id:False};turn_open=False;submitted=False
    original_send=send
    def send(frame):
        with send_lock:original_send(frame)
    transport_issue='内核关闭了通信通道'
    def disconnected(method):
        # With inherited Windows pipes there is no separate socket bootstrap.
        # EOF can precede process exit and the stderr reader by a scheduling tick.
        if proc.poll() is None:
            try:proc.wait(timeout=.25)
            except subprocess.TimeoutExpired:pass
        if proc.returncode is not None:drain.join(timeout=.25)
        return ValueError(runtime_failure(method,transport_issue,proc.returncode,stderr_tail))
    def reader():
        nonlocal transport_issue
        try:
            while not stopped.is_set():
                raw=stream.readline()
                if not raw:return
                frame=json.loads(raw)
                if frame.get('method'):
                    if frame.get('id') is not None:
                        def respond(frame=frame,owner=_request_id):
                            try:
                                if frame['method']!='host/interact':raise ValueError('Unsupported host method')
                                send({'id':frame['id'],'result':interact(frame.get('params') or {},owner)})
                            except Exception:send({'id':frame['id'],'error':{'code':-32603,'message':'Native host interaction failed'}})
                        threading.Thread(target=respond,daemon=True).start()
                    else:event(frame['method'],frame.get('params') or {})
                else:
                    with rpc_lock:slot=pending.get(frame.get('id'))
                    if slot:slot.put(frame)
        except OSError as error:
            transport_issue='读取失败，OS '+str(getattr(error,'winerror',None) or error.errno)
        except ValueError:
            transport_issue='内核响应格式无效'
        finally:
            with rpc_lock:
                stopped.set()
                for slot in pending.values():slot.put(None)
            input_queue.put(None)
    def rpc(method,params):
        nonlocal sequence,submitted
        slot=queue.Queue()
        foreground=method in ('session/prompt','session/compact')
        changing=method=='session/skill' or method=='workspace/trust' and 'trusted' in params
        with rpc_lock:
            if stopped.is_set():raise disconnected(method)
            sequence+=1;request_id=sequence;pending[request_id]=slot
        try:
            frame={'id':request_id,'method':method,'params':params}
            if foreground or changing:
                with turn_lock:
                    if _turn_cancelled:raise ValueError('Loop turn cancelled')
                    send(frame)
                    submitted=foreground
            else:send(frame)
            try:
                # A failing native MCP bootstrap can terminate a single Rust
                # worker while leaving the runtime and its socket alive.
                bootstrap=method in ('initialize','session/new','session/load')
                frame=slot.get(timeout=45 if bootstrap else None)
            except queue.Empty:
                raise ValueError('Loop 初始化未完成，请检查本地 MCP 服务') from None
            if frame is None:raise disconnected(method)
            if frame.get('error'):raise ValueError(frame['error'].get('message','Loop Runtime request failed'))
            return frame.get('result')
        except (BrokenPipeError,ConnectionResetError):
            raise disconnected(method) from None
        finally:
            if foreground:
                with turn_lock:submitted=False
            with rpc_lock:pending.pop(request_id,None)
    def workspace_ref():
        return {'workspace_id':rpc('session/config',{'session':session})['workspace_id']}
    def available_commands(params):
        ref=workspace_ref()
        rows=[]
        for item in rpc('workspace/templates',ref).get('templates') or []:
            name=item['name']
            if name and name.lower() not in RESERVED and not name.startswith('skill:'):
                rows.append({'name':name,'description':item.get('description','')})
        for item in rpc('workspace/skills',ref).get('skills') or []:
            if item.get('enabled') and item.get('name'):
                rows.append({'name':'skill:'+item['name'],'description':item.get('description','')})
        if (not runtime.get('planMode') and not runtime.get('parentWorkflowSession')
            and params.get('desktopMenu',not runtime.get('remoteClient'))):
            trust=rpc('workspace/trust',ref)
            trusted=trust['trusted'] or isolated is not None
            present=any((workspace/path).exists() for path in ('.loop/prompts','.loop/skills','.agents/skills',
                '.claude/skills','.loop/hooks','.loop/extensions','.loop/settings.json','.loop/SYSTEM.md','.loop/APPEND_SYSTEM.md'))
            if (trusted or present) and permission=='full-access':
                rows.append({'name':'trust','description':'撤销 Loop 对本项目的信任' if trusted else '审核 Loop 项目信任范围'})
        return rows
    def change_trust(current,args):
        if current.get('remoteClient') or current.get('planMode') or current.get('parentWorkflowSession'):
            raise ValueError('请在本机普通会话中管理 Loop 项目信任')
        if isolated is not None:
            raise ValueError('当前会话未加载可执行项目配置。请回到本机完全访问模式管理 Loop 项目信任')
        ref=workspace_ref()
        state=rpc('workspace/trust',ref)
        if args not in ('','on','off'):raise ValueError('请使用 /trust、/trust on 或 /trust off')
        grant=not state['trusted'] if not args else args=='on'
        if grant==state['trusted']:
            emit('text',text='Loop 已信任此项目。' if grant else 'Loop 尚未信任此项目。')
            return
        if grant and (permission!='full-access' or current.get('permission')!='danger-full-access'):
            raise ValueError('授予项目配置执行权限需要本机完全访问模式')
        summary='信任此项目的 Loop 配置？' if grant else '撤销 Loop 对此项目的信任？'
        preview=str(workspace)+'\n'+('Loop 将在当前原生配置中持续信任这个目录，加载项目设置、技能、提示词和 hooks。hooks 可以在本机执行命令。可用 /trust off 撤销。'
                                   if grant else 'Loop 将停止信任此项目的设置、技能、提示词和 hooks。已运行的命令不会被撤销。')
        payload={'requestId':_request_id,'id':'loop-trust-'+str(_request_id),'name':'workspace/trust','summary':summary,'preview':preview}
        conn=http.client.HTTPConnection('127.0.0.1',parsed.port,timeout=180)
        try:
            conn.request('POST','/native/approval',json.dumps(payload).encode(),
                         {'Content-Type':'application/json','Authorization':'Bearer '+key})
            response=conn.getresponse()
            approved=response.status==200 and json.loads(response.read()).get('allow') is True
        finally:conn.close()
        if not approved or _turn_cancelled:
            emit('text',text='Loop 项目信任未更改。')
            return
        result=rpc('workspace/trust',{**ref,'trusted':grant,'expected_revision':state['revision']})
        if result.get('trusted') is not grant:raise ValueError('Loop 未应用信任设置')
        emit('native',executor='loop',operation='workspace/trust',result=result)
        emit('text',text='Loop 已信任此项目。' if grant else '已撤销 Loop 对此项目的信任。')
    def command_input(current,text):
        line=text.strip()
        if not line.startswith('/') or len(line)<2:return text
        parts=line[1:].split(None,1)
        if not parts:return text
        command=parts[0]
        args=parts[1].strip() if len(parts)>1 else ''
        if command=='trust':
            change_trust(current,args)
            return None
        if command.lower() in RESERVED:return text
        if command.startswith('skill:'):
            name=command[6:]
            skills=rpc('workspace/skills',workspace_ref()).get('skills') or []
            if not any(item.get('enabled') and item.get('name')==name for item in skills):
                raise ValueError('当前 Loop 工作区未启用此技能')
            result=rpc('session/skill',{'session':session,'name':name,'active':True})
            emit('native',executor='loop',operation='session/skill',result=result,name=name)
            if not args:emit('text',text=f'已激活技能 {name}。')
            return args or None
        ref=workspace_ref()
        templates=rpc('workspace/templates',ref)
        if not any(item.get('name')==command for item in templates.get('templates') or []):return text
        rendered=rpc('workspace/templates',{**ref,'name':command,'args':template_args(args)})
        value=rendered.get('text')
        if not isinstance(value,str) or not value.strip():raise ValueError('Loop 模板内容为空')
        return value
    def live_children():
        return [row for row in rpc('session/list',{}) if row.get('live') and row.get('busy')
                and row.get('parent')==session and row.get('ref',{}).get('native_id')
                and row['ref']!=session and row['ref']['native_id']!=session['native_id']]
    def discover_children():
        with tool_lock:
            requests={ident:(tools[ident],child_updates(agent,trace)) for ident,trace in child_logs.items()
                      if ident in tools}
            if not any(target and ident not in children for ident,(_,target) in requests.items()):return
        candidates=live_children()
        with tool_lock:
            for ident,(row,target) in requests.items():
                if not target or ident in children or tools.get(ident) is not row:continue
                matches=[child for child in candidates if child['ref']['native_id']==target]
                if len(matches)!=1:continue
                child=matches[0];task_id=child['ref']['native_id']
                if any(candidate['ref']==child['ref'] for candidate in children.values()):continue
                children[ident]=child
                emit('tool',id=ident,state='running',**row,childSessionId=task_id,
                     stopControl={'taskId':task_id,'executionId':ident})
    def stop_child(params):
        task_id=params.get('taskId');ident=params.get('executionId')
        with tool_lock:
            child=children.get(ident)
            if not task_id or not child or child['ref']['native_id']!=task_id or child.get('stopping'):
                raise ValueError('子任务已结束或执行标识已失效')
        if not any(row['ref']==child['ref'] for row in live_children()):raise ValueError('子任务已结束')
        with tool_lock:
            if children.get(ident) is not child or child.get('stopping'):raise ValueError('子任务已结束')
            send({'method':'session/cancel','params':{'session':child['ref']}})
            child['stopping']=True
        return {'accepted':True}
    def input_reader():
        global _turn_cancelled
        try:
            for line in sys.stdin:
                item=json.loads(line)
                if item.get('kind')=='cancel':
                    with turn_lock:
                        rid=item.get('requestId',_request_id)
                        if rid in waiting:waiting[rid]=True
                        elif turn_open and rid==_request_id and not _turn_cancelled:
                            _turn_cancelled=True
                            if submitted:send({'method':'session/cancel','params':{'session':session}})
                elif item.get('kind')=='shutdown':break
                elif item.get('kind')=='native_request':
                    def control(item=item):
                        try:
                            if not initialized.wait(30):raise ValueError('Loop Runtime startup timed out')
                            if (item.get('method') in ('initialize','session/new','session/load','session/prompt','session/compact','session/workflow','session/skill')
                                or item.get('method')=='workspace/trust' and 'trusted' in (item.get('params') or {})
                                or item.get('method')=='session/permission_mode' and 'mode' in (item.get('params') or {})):
                                raise ValueError('Use the owned native turn API for this operation')
                            if item['method']=='natsum/subagent/stop':result=stop_child(item.get('params') or {})
                            elif item['method']=='natsum/availableCommands':result=available_commands(item.get('params') or {})
                            else:result=rpc(item['method'],item.get('params') or {})
                            emit('native_response',id=item.get('id'),result=result)
                        except (OSError,ValueError,KeyError,TypeError) as error:
                            emit('native_response',id=item.get('id'),error={'message':str(error)})
                    threading.Thread(target=control,daemon=True).start()
                else:
                    with turn_lock:waiting[item.get('requestId')]=False
                    input_queue.put(item)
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
        if actor:threading.Thread(target=input_reader,daemon=True).start()
        if sock is None:
            stream=proc.stdout
        else:
            for _ in range(200):
                try:sock.connect(sock_path);break
                except (FileNotFoundError,ConnectionRefusedError):
                    if proc.poll() is not None:
                        raise disconnected('initialize')
                    time.sleep(.05)
            else:raise ValueError('Loop Runtime startup timed out')
            stream=sock.makefile('rb')
        threading.Thread(target=reader,daemon=True).start()
        # 没有 interact 协商时 Loop 会永久保留待批请求而不发 host/interact。
        initial=rpc('initialize',{'protocol_version':1,'client_info':{'name':'Natsum','version':'0.2.0'},'client_capabilities':{'interact':True}})
        system='\n\n'.join(m['content'] for m in data['messages'] if m['role']=='system')
        if prefix:
            system+='\n\nThe bash tool in this workspace runs Windows PowerShell without a profile. Use PowerShell syntax.'
        spec={'cwd':str(workspace),'options':{'provider':'natsum','model':data['model'],'permission_mode':permission,'append_system_prompt':system}}
        if state.get('session'):
            ref={**state['session'],'instance':initial['instance']}
            session=rpc('session/load',{'session':ref,'spec':spec})
        else:session=rpc('session/new',spec)
        sync_permission(rpc,session,permission,opening=True)
        save_private(state_file,{**state,'session':session,'sessionId':session['native_id']})
        emit('native_session',sessionId=session['native_id'])
        for sig in (signal.SIGTERM,signal.SIGINT):previous[sig]=signal.signal(sig,cancel)
        if actor:
            initialized.set()
            state_lock=threading.Lock()
            def publish_activity():
                # 同一把锁覆盖状态查询和投递，避免旧轮询迟到覆盖终态。
                with state_lock:
                    busy=rpc('runtime/status',{}).get('busy',0)
                    if busy:discover_children()
                    emit('background',scope='actor',active=bool(busy),count=int(busy) if isinstance(busy,(bool,int)) else None)
            def observe():
                while not stopped.wait(.5):
                    try:publish_activity()
                    except (OSError,ValueError):return
            threading.Thread(target=observe,daemon=True).start()
        fresh=not state.get('session')
        opened=True
        while data is not None:
            with turn_lock:
                _request_id=data.get('requestId')
                _turn_cancelled=waiting.pop(_request_id,False)
                turn_open=True
            _visible_text='';used_prompt=False;local_control=False
            try:
                if permission_mode(data.get('runtime') or {})!=requested:
                    raise ValueError('Loop 权限已变更，请重新连接本会话')
                if not opened and not _turn_cancelled:
                    sync_permission(rpc,session,permission,opening=False)
                opened=False
                prompt=data['messages'][-1]['content']
                if _turn_cancelled or data.get('runtime',{}).get('operation')=='initialize':
                    pass
                elif prompt.strip()=='/compact' or prompt.strip().startswith('/compact '):
                    try:
                        report=rpc('session/compact',{'session':session,'instructions':prompt.strip()[8:].strip() or None})
                    except (ValueError, RuntimeError) as exc:
                        if str(exc).lower()!='compaction: nothing to compact':raise
                        report={'status':'noop'}
                    if isinstance(report,dict) and report.get('status')!='noop':
                        report={**report,'status':report.get('status','success')}
                        for source,key in (('tokens_before','tokensBefore'),('tokens_after','tokensAfter')):
                            if isinstance(report.get(source),int):report[key]=report[source]
                    if actor and report.get('status')!='noop':
                        # Compact replaces the live runtime context. Reattach
                        # the client to the existing session at its new cursor.
                        # Never replay a historical update as live output.
                        rpc('session/attach',{'session':session,'after_seq':2**53-1})
                    emit('native',executor='loop',operation='compact',event={'reason':'manual'},result=report)
                    if not isinstance(report,dict) or report.get('status')!='noop':
                        emit('text',text='Loop 原生上下文压缩已完成。')
                elif (expanded:=command_input(data.get('runtime',{}),prompt)) is not None:
                    prompt,visible_prefix=visible_prompt(data,fresh,state,expanded);used_prompt=True
                    result=rpc('session/prompt',{'session':session,'content':[{'type':'text','text':prompt}]})
                    if result.get('stop')!='end_turn':raise ValueError('Loop stopped: '+str(result.get('stop')))
                    if not actor:
                        idle=0
                        while idle<3:
                            status=rpc('runtime/status',{});idle=idle+1 if not status.get('busy') else 0
                            if idle<3:time.sleep(.2)
                else:
                    local_control=True
                    emit('native',executor='loop',operation='localCommand',result={'controlOnly':True})
                # 先发布内核真实的剩余工作数，避免已结束的编辑在下一个
                # 轮询周期内仍阻止撤销，也不会清除真正的后台任务。
                if actor:publish_activity()
                with turn_lock:
                    turn_open=False
                    emit('done')
                if not _turn_cancelled:fresh=False
            except (ValueError,OSError,KeyError,TypeError) as error:
                if not actor:raise
                try:publish_activity()
                except (OSError,ValueError):pass
                with turn_lock:
                    turn_open=False
                    emit('error',message=str(error))
            if used_prompt or local_control and _visible_text:
                private_entry(state_file)
                state=json.loads(state_file.read_text())
                answer={'role':'assistant','content':_visible_text}
                if local_control:
                    pair=[_fingerprint(data['messages'][-1]),_fingerprint(answer)]
                    state['localControlPairs']=(state.get('localControlPairs',[])+[pair])[-64:]
                else:
                    messages=[*visible_prior(data,state),data['messages'][-1]]
                    if _visible_text:messages.append(answer)
                    state['visibleFingerprints']=(visible_prefix+[_fingerprint(m) for m in messages])[-128:]
                save_private(state_file,state)
            if not actor:break
            emit('actor_ready');data=input_queue.get()
    finally:
        stopped.set()
        for sig,handler in previous.items():signal.signal(sig,handler)
        if sock is None:
            # EOF lets Loop cancel its workers and flush the native session.
            try:proc.stdin.close()
            except OSError:pass
        else:
            try:sock.shutdown(socket.SHUT_RDWR)
            except OSError:pass
            sock.close()
            proc.terminate()
        try:proc.wait(timeout=3)
        except subprocess.TimeoutExpired:proc.kill();proc.wait()
        if stream:stream.close()
        drain.join(timeout=.5)
        if sock is not None:
            try:Path(sock_path).unlink()
            except FileNotFoundError:pass
            try:socket_dir.rmdir()
            except OSError:pass
        if isolated is not None:isolated.cleanup()

def main():
    if sys.argv[1:]==['--help']:
        print('Natsum Loop native Runtime JSONL bridge');return 0
    try:run(json.loads(sys.stdin.readline()));return 0
    except (ValueError,OSError,KeyError,TypeError) as error:emit('error',message=str(error));return 1
if __name__=='__main__':raise SystemExit(main())
