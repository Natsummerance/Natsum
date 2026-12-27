"""Capability-only transport to the original Electron Browser executor.

No browser engine or agent loop lives here. A verified unique physical Host
executes the original list/execute payload and returns its original result.
"""
import copy
import json
from pathlib import Path
import secrets
import threading
import time
from uuid import uuid4
from omlx import ModelError

HOST_PORTS=frozenset({'list','execute','ambient','topicResource.validate','topicResource.read','appControl.openSession','cuaState.report','cuaPip.lifecycle'})


def principal(bridge):
    account=getattr(bridge,'account_bridge',None)
    if account is None and hasattr(bridge,'account') and hasattr(bridge,'token'):account=bridge
    if account is None:return None
    row=account.account._get(account.token)
    if not row:raise ModelError(401,'account_required','Browser Host 身份已失效')
    return (row['origin'],str(row['user']['id']))


class NativeBrowser:
    def __init__(self,owner=None):
        self.owner=owner
        self.lock=threading.RLock()
        self.hosts={}
        self.requests={}

    def _sweep(self):
        now=time.monotonic()
        for host_id,host in list(self.hosts.items()):
            if now-host['touched']>120:self._remove(host_id,'Original Browser Host lease expired')
        for key,row in list(self.requests.items()):
            if row['ready'].is_set() and now-row['created']>120:self.requests.pop(key)

    def _remove(self,host_id,message):
        self.hosts.pop(host_id,None)
        for row in self.requests.values():
            if row['hostId']==host_id and not row['ready'].is_set():
                row['error']={'code':'browser_host_disconnected','message':message};row['ready'].set()

    def call(self,method,params,workspace,bridge):
        if not isinstance(params,dict):raise ModelError(400,'invalid_browser_host','Browser Host 参数无效')
        host_id=params.get('hostId')
        if not isinstance(host_id,str) or not 1<=len(host_id)<=128:raise ModelError(400,'invalid_browser_host','Browser Host 标识无效')
        with self.lock:
            self._sweep();host=self.hosts.get(host_id)
            if method=='register':
                if params.get('clientMode')!='desktop-continuous' or str(Path(params.get('workspacePath','')).resolve())!=workspace:
                    raise ModelError(403,'browser_host_scope','Browser Host 必须绑定当前真实本机工作区')
                identity=principal(bridge)
                ports=params.get('ports',['list','execute'])
                if not isinstance(ports,list) or len(ports)>len(HOST_PORTS) or any(not isinstance(port,str) or port not in HOST_PORTS for port in ports):
                    raise ModelError(400,'invalid_host_ports','原始 Host 回调目录无效')
                if host is not None:
                    if host['principal']!=identity or host['workspace']!=workspace:
                        raise ModelError(403,'browser_host_identity','Browser Host 已绑定其他账号或工作区')
                    host['touched']=time.monotonic();host['ports']=frozenset(ports)
                    return {'hostId':host_id,'leaseId':host['leaseId']}
                if len(self.hosts)>=128:raise ModelError(409,'browser_host_capacity','Browser Host 已达容量')
                host={'leaseId':secrets.token_urlsafe(32),'workspace':workspace,'principal':identity,
                      'seq':0,'ack':0,'queue':[],'touched':time.monotonic(),'ports':frozenset(ports),'controls':set(),'projects':params.get('registeredProjects') is True}
                self.hosts[host_id]=host
                return {'hostId':host_id,'leaseId':host['leaseId']}
            if host is None or not isinstance(params.get('leaseId'),str) or not secrets.compare_digest(host['leaseId'],params['leaseId']):
                raise ModelError(410,'browser_host_unknown','Browser Host lease 已结束')
            if method=='unregister':
                # A random owned lease can only revoke itself after logout.
                self._remove(host_id,'Original Browser Host disconnected');return {'closed':True}
            if host['principal']!=principal(bridge) or host['workspace']!=workspace:
                raise ModelError(403,'browser_host_identity','Browser Host lease 不属于当前账号与工作区')
            host['touched']=time.monotonic()
            if method=='poll':
                after=params.get('after',0)
                if type(after) is not int or not host['ack']<=after<=host['seq']:
                    raise ModelError(400,'invalid_browser_cursor','Browser Host 游标无效')
                host['ack']=after
                host['queue']=[row for row in host['queue'] if row['sequence']>after]
                rows=host['queue'][:32]
                return {'requests':[{key:copy.deepcopy(row[key]) for key in ('id','method','params','projectRoot') if key in row} for row in rows],
                        'cursor':rows[-1]['sequence'] if rows else after}
            if method=='respond':
                if params.get('id') in host['controls']:
                    host['controls'].discard(params['id']);return {'accepted':True}
                request=next((row for row in self.requests.values() if row['id']==params.get('id') and row['hostId']==host_id),None)
                if request is None:raise ModelError(409,'browser_request_unknown','Browser 请求不属于此 Host')
                if not request['ready'].is_set():
                    if ('result' in params)==('error' in params):raise ModelError(400,'invalid_browser_response','Browser 响应必须是原结果或原错误')
                    request.update({key:copy.deepcopy(params[key]) for key in ('result','error') if key in params});request['ready'].set()
                return {'accepted':True}
            raise ModelError(400,'invalid_browser_host','未知 Browser Host 操作')

    def ambient(self,sid,workspace,bridge,cancelled=None):
        """Use only a unique physical Gloom window for this account and project."""
        if not isinstance(sid,str) or not sid or not self.hosts:
            return None
        key=('ambient',uuid4().hex)
        try:
            value=self.dispatch(key,'ambient',dict(sessionId=sid,workspacePath=workspace,
                clientMode='desktop-continuous'),workspace,bridge,cancelled=cancelled,timeout=.7)
            if not isinstance(value,dict):return None
            result={}
            widgets=value.get('widgets')
            if (isinstance(widgets,list) and 0<len(widgets)<=100
                    and all(isinstance(row,dict) and set(row)=={'path','state'} and isinstance(row['path'],str)
                            and row['state'] is not None for row in widgets)
                    and len(json.dumps(widgets,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode())<=65536):
                result['widgets']=widgets
            browser=value.get('browser')
            if not isinstance(browser,dict) or type(browser.get('tabCount')) is not int or not 1<=browser['tabCount']<=100:
                return result or None
            result['browser']={'tabCount':browser['tabCount']}
            url=browser.get('currentUrl')
            if (isinstance(url,str) and 0<len(url)<=4096 and url.startswith(('about:','https://','http://'))
                    and not any(char in url for char in '\r\n\t<>?#')):
                from urllib.parse import urlsplit
                parsed=urlsplit(url)
                if parsed.username is None and parsed.password is None and (parsed.hostname or url=='about:blank'):
                    result['browser']['currentUrl']=url
            return result
        except (ModelError, ValueError):
            # Ambient state is optional. A closing window must not block a prompt.
            return None
        finally:
            with self.lock:
                # Retain only a cancelled request's identity, so a late
                # response is acknowledged without detaching the window.
                row=self.requests.get(key)
                if not row or 'error' not in row:self.requests.pop(key,None)

    def _project_host(self,workspace):
        # One physical Gloom window serves several registered projects. The
        # request owner supplies its canonical path, never a renderer hint.
        root=getattr(getattr(self.owner,'workspace',None),'root',None)
        if not root or root==workspace:return None
        projects=getattr(self.owner,'workspace_contexts',None)
        if projects is None:return None
        with projects.lock:
            current=projects.contexts.get(workspace)
            if current is None or current.workspace.root!=workspace:return None
            if not projects._registered(Path(workspace)):return None
        return root

    def dispatch(self,key,method,params,workspace,bridge,*,cancelled=None,timeout=120):
        if method not in HOST_PORTS or not isinstance(params,dict):raise ModelError(400,'invalid_browser_request','原始 Host 请求无效')
        identity=principal(bridge)
        project_host=self._project_host(workspace)
        if project_host and method in ('ambient','list','execute') and (
                params.get('workspacePath')!=workspace or params.get('workspaceKey',workspace)!=workspace
                or params.get('workspaceIdentity') or params.get('remoteSessionId')):
            raise ModelError(403,'browser_workspace_owner','Browser 请求与所属项目不一致')
        with self.lock:
            self._sweep()
            row=self.requests.get(key)
            if row is None:
                hosts=[(host_id,host) for host_id,host in self.hosts.items() if host['workspace']==workspace and host['principal']==identity and method in host['ports']]
                if not hosts and project_host:
                    hosts=[(host_id,host) for host_id,host in self.hosts.items()
                           if host['workspace']==project_host and host['projects']
                           and host['principal']==identity and method in host['ports']]
                if len(hosts)!=1:
                    raise ModelError(409,'browser_host_unavailable' if not hosts else 'browser_host_ambiguous','没有唯一的已绑定原生 Browser Host，未选择其他窗口执行')
                if sum(not value['ready'].is_set() for value in self.requests.values())>=128:raise ModelError(409,'browser_capacity','Browser 待处理请求已达容量')
                host_id,host=hosts[0]
                row={'id':uuid4().hex,'hostId':host_id,'principal':identity,'workspace':workspace,'method':method,
                     'params':copy.deepcopy(params),'created':time.monotonic(),'ready':threading.Event()}
                self.requests[key]=row;host['seq']+=1
                host['queue'].append({'id':row['id'],'method':method,'params':copy.deepcopy(params),
                                      **({'projectRoot':workspace} if workspace!=host['workspace'] else {}),
                                      'sequence':host['seq']})
            elif row['principal']!=identity or row['workspace']!=workspace or row['method']!=method or row['params']!=params:
                raise ModelError(409,'browser_request_conflict','Browser correlation 已属于另一条请求')
        while not row['ready'].wait(.1):
            if time.monotonic()-row['created']>timeout or cancelled is not None and cancelled.is_set():
                self.cancel(key)
        if 'error' in row:
            error=ModelError(409,'browser_execution_error',str(row['error'].get('message','Original Browser execution failed')))
            error.data=copy.deepcopy(row['error']);raise error
        return copy.deepcopy(row.get('result'))

    def cancel(self,key):
        with self.lock:
            row=self.requests.get(key)
            if row is None or row['ready'].is_set():return False
            row['error']={'code':'browser_request_interrupted','message':'Original Host request was cancelled or timed out'};row['ready'].set()
            host=self.hosts.get(row['hostId'])
            if host is not None:
                host['seq']+=1
                control_id=uuid4().hex;host['controls'].add(control_id)
                host['queue'].append({'id':control_id,'method':'host.cancel','params':{'requestId':row['id']},'sequence':host['seq']})
            return True


_setup=threading.Lock()
def browser_owner(server):
    root=getattr(server,'owner',server)
    with _setup:
        if not hasattr(root,'native_browser'):root.native_browser=NativeBrowser(root)
        return root.native_browser
