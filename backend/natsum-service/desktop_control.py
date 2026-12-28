"""Desktop-only tools over the active kernel's existing, authenticated MCP.

Each operation rechecks the foreground owner, permissions and local switch.
Browser calls use Gloom's attached BrowserCommand port; no debugging port,
separate Chromium installation or third-party broker is required.
"""
from contextlib import suppress
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from uuid import uuid4

import host_process
from host_platform import WINDOWS, node_executable
from knowledge import browser
from knowledge.store import private_directory
from knowledge.tools import available, writable

LOCK = threading.RLock()
INPUT = threading.RLock()
TEXT = {'type':'string'}
NUMBER = {'type':'number'}
INDEX = {'type':'integer','minimum':0}
BOOL = {'type':'boolean'}
XY = dict(x=NUMBER,y=NUMBER)
POINTER = dict(ref=TEXT,**XY)
BUTTON = {'type':'string','enum':['left','right','middle']}
TOOLS = {}


def add(name, title, fields=None, required=(), read=False):
    TOOLS[name] = dict(name=name,description=title,inputSchema={
        'type':'object','properties':fields or {},'required':list(required),'additionalProperties':False},
        annotations=dict(readOnlyHint=read,destructiveHint=not read,openWorldHint=True))


add('computer_elements','读取前台或指定窗口的控件。优先使用控件编号。',{'app':TEXT},read=True)
add('computer_click_element','按上次观察的控件编号点击。',dict(id=INDEX,app=TEXT),['id'])
add('computer_set_value','按上次观察的控件编号填写。',dict(id=INDEX,app=TEXT,value=TEXT),['id','value'])
add('computer_screenshot','主屏截图。坐标以截图像素为准。',read=True)
add('computer_click','按截图坐标点击。',dict(**XY,button=BUTTON,clickCount=dict(type='integer',minimum=1,maximum=4)),XY)
add('computer_move','移动鼠标。',XY,XY)
add('computer_drag','从 x,y 拖到 toX,toY。',dict(**XY,toX=NUMBER,toY=NUMBER),['x','y','toX','toY'])
add('computer_scroll','滚动。',dict(**XY,direction=dict(type='string',enum=['up','down','left','right']),
                                amount=dict(type='integer',minimum=1,maximum=10)))
add('computer_type','在焦点处输入文字。',dict(text=TEXT),['text'])
add('computer_key','按键或组合键，例如 ctrl+c。',dict(key=TEXT),['key'])
add('browser_navigate','在当前会话的浏览器中打开网页。',{'url':TEXT,'newTab':BOOL},['url'])
add('browser_snapshot','读取当前标签页的可见元素和 ref。',read=True)
add('browser_take_screenshot','查看当前标签页截图。',dict(fullPage=BOOL),read=True)
add('browser_click','按 ref 或页面坐标点击。',dict(**POINTER,button=BUTTON,doubleClick=BOOL))
add('browser_type','向当前页面输入，提供 ref 时填充该控件。',dict(ref=TEXT,text=TEXT,submit=BOOL),['text'])
add('browser_press_key','在网页按键。',dict(ref=TEXT,key=TEXT),['key'])
add('browser_scroll','滚动网页。',POINTER)
add('browser_select_option','设置下拉选项。',dict(ref=TEXT,values=dict(type='array',items=TEXT)),['ref','values'])
add('browser_check','设置网页复选框。',dict(ref=TEXT,checked=BOOL),['ref','checked'])
add('browser_hover','悬停。',POINTER)
add('browser_drag','拖动网页元素。',dict(fromRef=TEXT,toRef=TEXT),['fromRef','toRef'])
add('browser_tabs','列出、切换或关闭本会话打开的标签页。',dict(action=dict(type='string',enum=['list','select','close']),index=INDEX),['action'])
add('browser_navigate_back','返回上一页。')
add('browser_reload','重新加载当前页。')

READ = {n for n,t in TOOLS.items() if t['annotations']['readOnlyHint']}


def consent(root, value=None):
    if not root or sys.platform not in ('darwin','win32'):return False
    directory=Path(root)/'features'
    path=directory/'computer-use.json'
    with LOCK:
        if value is not None:
            if type(value) is not bool:raise ValueError('开关无效')
            private_directory(directory)
            with tempfile.NamedTemporaryFile(dir=directory,delete=False) as f:
                f.write(json.dumps({'enabled':value}).encode())
            os.replace(f.name,path)
        try:
            return (not path.is_symlink() and not directory.is_symlink() and
                not (WINDOWS and (path.is_junction() or directory.is_junction())) and
                path.is_file() and path.stat().st_size<128 and json.loads(path.read_bytes()).get('enabled') is True)
        except (OSError,ValueError,AttributeError):return False


def desktop_enabled(active):
    if not available(active):return False
    root=active.native_owner
    return consent(getattr(root,'owner',root).data_root)


def definitions(active):
    if not available(active):return []
    computer=getattr(active,'computer_control',False)
    web=getattr(active,'browser_research',False)
    return [tool for name,tool in TOOLS.items() if (web if name.startswith('browser_') else computer)
            and (name in READ or writable(active))]


def validate(name,args):
    rule=TOOLS[name]['inputSchema']
    if not isinstance(args,dict) or not set(rule['required'])<=set(args)<=set(rule['properties']):
        raise ValueError('操作参数不完整')
    for key,value in args.items():
        item=rule['properties'][key]
        kind=item['type']
        if (kind=='string' and (not isinstance(value,str) or len(value)>4000 or '\0' in value)
            or kind=='boolean' and type(value)!=bool
            or kind in ('integer','number') and (type(value) not in (int,float) or
               kind=='integer' and type(value)!=int or not math.isfinite(value)
               or not item.get('minimum',-50000)<=value<=item.get('maximum',50000))
            or kind=='array' and (not isinstance(value,list) or not 1<=len(value)<=128 or
                                   any(not isinstance(x,str) or len(x)>1000 for x in value))
            or 'enum' in item and value not in item['enum']):
            raise ValueError('操作参数无效')


def authorize(active,name,current):
    if (not available(active) or active.cancelled.is_set() or active is not current() or
            name not in READ and not writable(active)):
        raise ValueError('当前会话不允许此操作')
    if name.startswith('computer_'):
        if not getattr(active,'computer_control',False) or not desktop_enabled(active):
            raise ValueError('电脑控制已关闭')
    elif not getattr(active,'browser_research',False) or not browser.enabled(active):
        raise ValueError('浏览器控制已关闭')


def perform(active,name,args,current):
    if WINDOWS:
        command=[sys.executable,'-I','-B','-X','utf8',str(Path(__file__).with_name('win_computer.py'))]
    elif os.environ.get('NATSUM_MAC_CONTROL'):
        binary=Path(os.environ['NATSUM_MAC_CONTROL'])
        if not binary.is_absolute() or binary.is_symlink() or not binary.is_file():
            raise ValueError('未找到电脑控制组件')
        command=[str(binary)]
    else:
        command=[node_executable(),str(Path(__file__).parents[1]/'natsum-tools/computer-action.mjs')]
    proc=host_process.spawn(command,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                            env={k:os.environ[k] for k in ('PATH','HOME','USERPROFILE','TMPDIR','LANG','SystemRoot') if k in os.environ},
                            start_new_session=True)
    packet=json.dumps(dict(name=name,arguments=args)).encode()
    try:
        for _ in range(150):
            try:
                output,_=proc.communicate(packet,timeout=.25)
                break
            except subprocess.TimeoutExpired:
                packet=None
                authorize(active,name,current)
        else:
            raise ValueError('操作超时')
        if proc.returncode:raise ValueError('请检查系统权限')
        return json.loads(output)
    finally:
        if proc.poll() is None:
            with suppress(OSError):host_process.stop_group(proc,force=True)
            proc.wait()
        for stream in (proc.stdin,proc.stdout):
            if stream:stream.close()


def tool_result(value):
    if not isinstance(value,dict) or value.get('error'):
        raise ValueError(str(value.get('error'))[:160] if isinstance(value,dict) else '无法读取操作结果')
    picture = value.pop('image', None)
    if isinstance(picture,dict):
        mime, data = picture.get('mimeType'), picture.get('base64')
    else:
        mime, data = 'image/png', picture
    # Never relay cookies, transport state or credentials from the browser.
    content = [{'type':'text','text':browser._SENSITIVE.sub('[已隐藏]',json.dumps(
        value,ensure_ascii=False,separators=(',',':')))[:65000]}]
    if data and mime in ('image/png','image/jpeg','image/webp'):
        if not isinstance(data,str) or len(data)>28*1024*1024:
            raise ValueError('截图过大，请截取可见区域')
        content.append({'type':'image','mimeType':mime,'data':data})
    return {'content':content}


class DesktopControls:
    """One controller per kernel worker. Only the creating session owns its tabs."""

    def __init__(self):
        self.lock = threading.RLock()
        self.closed = False
        self.connection = None
        self.owner = None
        self.tabs = []
        self.selected = None
        self.elements = {}

    def close(self):
        with self.lock:
            self.closed = True
            self._release()
            self.elements.clear()

    def _release(self):
        if self.connection:
            if 'controlScopeId' in self.connection:
                with suppress(Exception):
                    self._execute(self.owner,'releaseScope',closing=True,closeTabs=True)
            else:
                for tab in self.tabs:
                    with suppress(Exception):
                        self._execute(self.owner,'close',closing=True,tabId=tab)
        self.connection = self.owner = self.selected = None
        self.tabs.clear()

    def _execute(self,active,method,*,closing=False,**params):
        call = dict(self.connection, requestId=uuid4().hex, command={'method':method,**params})
        result = browser._host_call(active,'execute',call,closing=closing,timeout=3 if closing else 32)
        if not isinstance(result,dict) or result.get('ok') is not True:
            raise ValueError('网页操作未完成，请重新读取页面或打开链接')
        return result

    def _connect(self,active):
        target = browser._select(active)
        ctx = dict(browserId=target['id'],browserGeneration=target['generation'])
        if self.connection and (not all(self.connection[k]==v for k,v in ctx.items())
            or self.owner.runtime_context['sessionId']!=active.runtime_context['sessionId']):
            self._release()
        self.owner = active
        if self.connection:return
        self.connection = ctx
        self.embedded = target.get('type')=='iab'
        if target.get('metadata',{}).get('controlScopes')=='1':
            ctx['controlScopeId'] = 'desktop-'+uuid4().hex
            try:self._execute(active,'openScope')
            except Exception:
                self.connection = None
                raise

    def _web(self,active,name,params,current):
        method = name.removeprefix('browser_')
        args = params.copy()
        if method=='navigate':
            args['url'] = browser._url(args['url'],active.knowledge_query)
        self._connect(active)
        authorize(active,name,current)
        if method=='tabs':
            if args['action']!='list':
                index = args.get('index')
                if index is None or index>=len(self.tabs):raise ValueError('请选择当前会话的标签页')
                tab = self.tabs[index]
                if args['action']=='select':
                    self._execute(active,'activateTab',tabId=tab)
                    self.selected = tab
                else:
                    self._execute(active,'close',tabId=tab)
                    self.tabs.remove(tab)
                    if tab==self.selected:
                        self.selected = self.tabs[-1] if self.tabs else None
            return {'tabs':[dict(index=i,selected=t==self.selected) for i,t in enumerate(self.tabs)]}
        if method=='navigate' and (args.pop('newTab',False) or not self.selected):
            tab = self._execute(active,'newTab').get('tab',{}).get('tabId')
            if not tab:raise ValueError('无法创建标签页')
            self.tabs.append(tab)
            self.selected = tab
        if not self.selected:raise ValueError('请先打开网页')
        if method in ('click','hover') and bool(args.get('ref'))==({'x','y'}<=args.keys()):
            raise ValueError('请使用 ref 或一组坐标')
        if method=='snapshot':args['maxElements']=350
        submit = method=='type' and args.pop('submit',False)
        method={'take_screenshot':'screenshot','press_key':'press','select_option':'select',
                'navigate_back':'back'}.get(method,method)
        authorize(active,name,current)
        # A background guest may acknowledge Input.dispatchMouseEvent without
        # delivering it. For single DOM actions use the original snapshot map.
        # The page receives only a validated numeric ref, never the model text
        # as script. Text goes through Gloom's frame-aware input transport.
        if self.embedded and args.get('ref') and method in ('click','press','type') and (
                method!='click' or args.get('button','left')=='left' and not args.get('doubleClick')):
            import re
            ref=args['ref']
            if not re.fullmatch(r'e[0-9]{1,6}',ref):raise ValueError('请重新读取页面')
            action = {
                'click': 'el.click();return true',
                'type': 'el.focus();if(document.activeElement!==el)return false;el.select?.();return true',
                'press': 'el.focus();return document.activeElement===el'
            }[method]
            expression="""(() => {
                const el=window.__gloomRefs?.get('%s');
                if(!el?.isConnected || el.disabled || el.matches('[inert], [aria-disabled=true]'))return false;
                el.scrollIntoView({block:'center',inline:'center',behavior:'instant'});
                const r=el.getBoundingClientRect(),hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);
                if(!hit || !el.contains(hit))return false;
                %s
            })()"""%(ref,action)
            done=self._execute(active,'evaluate',tabId=self.selected,expression=expression)
            if done.get('value') is not True:raise ValueError('网页目标已变化或被遮挡，请重新读取页面')
            if method=='click':return {'ok':True}
            args.pop('ref')
            authorize(active,name,current)
        output = self._execute(active,method,tabId=self.selected,**args)
        if submit:
            authorize(active,name,current)
            output = self._execute(active,'press',tabId=self.selected,key='Enter')
        if method=='snapshot':
            data=output.get('snapshot',{})
            # The host's raw DOM carries selectors, attributes and form values.
            # Return accessible labels and refs, never a pre-filled field value.
            fields=('ref','tag','role','name','text','disabled','checked','inViewport','parentRef')
            items=[{k:row[k] for k in fields if k in row} for row in data.get('elements',[])]
            visible=[{k:row[k] for k in ('tag','role','name','text','ref') if k in row}
                     for row in data.get('dom',[]) if row.get('name') or row.get('text')]
            # Bare div/main text isn't included by Gloom's semantic snapshot.
            if not any(node.get('text') and node.get('tag') not in ('a','button','label','option') for node in visible):
                authorize(active,name,current)
                article=self._execute(active,'evaluate',tabId=self.selected,expression=browser._VIEW).get('value')
                if isinstance(article,dict) and isinstance(article.get('text'),str):
                    visible.insert(0,{'tag':'main','text':article['text'][:12000]})
            return {'title':data.get('title'),'elements':items,'visible':visible[:250],
                    'truncated':bool(data.get('truncated') or data.get('domTruncated') or len(visible)>250)}
        return {k:output[k] for k in ('ok','image','title') if k in output}

    def _computer(self,active,name,params,current):
        args = params.copy()
        app = args.get('app') or 'frontmost'
        if app=='frontmost':args.pop('app',None)
        if name in ('computer_click_element','computer_set_value'):
            key = (app,args['id'])
            if key not in self.elements:raise ValueError('请先读取窗口控件')
            args['expected'] = self.elements[key]
        with INPUT:
            authorize(active,name,current)
            value = perform(active,name,args,current)
        if name=='computer_elements':
            self.elements.clear()
            for row in value.get('elements',[]):
                self.elements[(app,row['i'])] = row.pop('_state')
        return value

    def rpc(self,active,name,args,current):
        try:
            validate(name,args)
            authorize(active,name,current)
            if name not in READ and active.runtime_context.get('permission')=='read-only':
                agent = active.agent
                event = {'id':uuid4().hex,'name':name,'summary':TOOLS[name]['description']}
                preview = json.dumps(args,ensure_ascii=False)[:3500]
                if not agent.server.approvals.wait(agent,event,preview)['allow']:
                    raise ValueError('未允许本次操作')
            with self.lock:
                if self.closed:raise ValueError('会话已关闭')
                authorize(active,name,current)
                handler = self._web if name.startswith('browser_') else self._computer
                value = handler(active,name,args,current)
                authorize(active,name,current)
                return tool_result(value)
        except (ValueError,OSError,KeyError,TypeError,OverflowError,RuntimeError) as exc:
            message = str(exc)[:220] if isinstance(exc,ValueError) else '无法完成操作，请检查连接和权限'
            return {'isError':True,'content':[{'type':'text','text':message}]}
