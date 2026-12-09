"""Archived Task deletion over the existing native storage/history owner."""
import hashlib
import json
from pathlib import Path
import re
import stat
from uuid import uuid4
from native_storage import NativeStorage
from omlx import ModelError
from zcode_home import shared_plugin_link

class NativeTaskStorage:
    def __init__(self, services, *, account=None, client_mode='desktop-continuous', attachment_id=None):
        self.services=services
        self.server=services.server
        self.storage=NativeStorage(self.server)
        # Request-scoped first-party identity, never the server's last login.
        self.account=account
        self.client_mode=client_mode
        self.attachment_id=attachment_id

    def _zcode(self,sid):
        with self.services.lock:
            descriptor=self.services.sessions.get(sid,{})
            return descriptor.get('executor')=='zcode'

    def _official(self,method,params):
        # The original Agent factory performs native client grouping, strict
        # V4 schemas, revision checks, retained-artifact accounting and deletion.
        # In particular, a shared profile is not a per-session deletion unit.
        return self.services._facade(method,[params],self.account,self.client_mode,self.attachment_id)

    def _target(self,params):
        if not isinstance(params,dict):raise ModelError(400,'invalid_session_data','会话删除参数无效')
        sid=params.get('sessionId');workspace=params.get('workspace',{})
        if not isinstance(sid,str) or re.fullmatch(r'[A-Za-z0-9_-]{1,256}',sid) is None:
            raise ModelError(400,'invalid_session_data','会话标识无效')
        if (not isinstance(workspace,dict) or workspace.get('workspaceIdentity') or
            str(Path(workspace.get('workspacePath','')).resolve())!=self.server.workspace.root):
            raise ModelError(403,'workspace_mismatch','会话不属于此工作区')
        return sid

    def _owners(self):
        result={}
        for bucket,sid,row in self.storage._owners():
            if row.get('workspacePath')!=self.server.workspace.root:continue
            file=self.storage._profile(self.server.workspace.root,sid)/'owner.json'
            # Only the existing tiny ownership descriptor, never native chats.
            value=json.loads(file.read_text())
            result[sid]={key:value[key] for key in ('parentSessionId','nativeProfileOwner','nativeSessionId') if key in value}
        return result

    def _files(self,path):
        result=[]
        def visit(item):
            try:info=item.lstat()
            except FileNotFoundError:return
            if stat.S_ISLNK(info.st_mode):
                identity=shared_plugin_link(self.server.data_root,item)
                if identity is None:raise ModelError(409,'storage_symlink','会话数据包含未知链接，未删除')
                result.append((str(item.relative_to(path)),'shared-plugin-link',identity))
                return
            if stat.S_ISREG(info.st_mode):result.append((str(item.relative_to(path)),info.st_size,info.st_mtime_ns))
            elif stat.S_ISDIR(info.st_mode):
                for child in sorted(item.iterdir()):visit(child)
        visit(path)
        return result

    def preview(self,params):
        sid=self._target(params);workspace=self.server.workspace.root
        if self._zcode(sid):return self._official('previewSessionDeletion',params)
        with self.storage.lock:
            facts=self.storage._known();fact=facts.get((workspace,sid))
            meta=self.services._local('tasks','getTaskMeta',[{'taskId':sid,'workspacePath':workspace}])
            owners=self._owners();owner=owners.get(sid,{})
            native_id=owner.get('nativeSessionId',sid)
            children=sorted(child for child,row in owners.items() if child!=sid and
                (row.get('parentSessionId') in (sid,native_id) or row.get('nativeProfileOwner')==sid))
            path=self.storage._profile(workspace,sid);files=self._files(path)
            blocked=None
            runs=getattr(self.server,'runs',None)
            busy=runs is not None and runs.has_active(sid)
            pool=getattr(self.server,'native_actors',None)
            if pool is not None:
                with pool.lock:actors=[actor for key,actor in pool.actors.items() if key[:2]==(workspace,sid)]
                busy=busy or any(self.storage._busy(actor) for actor in actors if not actor.dead.is_set())
            if busy:blocked='running'
            elif not fact:blocked='not-found'
            elif not meta or not meta.get('archived'):blocked='not-archived'
            elif children or owner.get('nativeProfileOwner',sid)!=sid:blocked='in-use'
            revision=hashlib.sha256(json.dumps([sid,fact,meta,owners.get(sid),children,files],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
            forks=[{'sessionId':child,'title':child} for child in children]
            return {'sessionId':sid,'revision':revision,'sessionIds':[sid] if fact else [],'forks':forks,
                'retainedArtifacts':[],'deletedFiles':len(files),'incomplete':False,'completed':not bool(fact),
                **({'blockedReason':blocked} if blocked else {})}

    def preview_many(self,params):
        items=params.get('items')
        if not isinstance(items,list) or not 1<=len(items)<=100:raise ModelError(400,'invalid_session_data','批量删除预检参数无效')
        result=[None]*len(items);native=[];positions=[]
        for index,item in enumerate(items):
            try:
                sid=self._target(item)
                if self._zcode(sid):native.append(item);positions.append(index)
                else:result[index]={'preview':self.preview(item)}
            except ModelError as error:result[index]={'error':{'code':error.code}}
        if native:
            # One original batch, not N independent whole-store scans. Its
            # original factory groups by actual CLI client and preserves each
            # member's error/revision without broadening the non-ZCode guard.
            try:
                batch=self._official('previewSessionDeletions',{'items':native})['results']
                if len(batch)!=len(native):raise ModelError(502,'native_deletion_batch_mismatch','官方删除预检返回数量不一致')
                for index,value in zip(positions,batch):result[index]=value
            except ModelError as error:
                for index in positions:result[index]={'error':{'code':error.code}}
        return {'results':result}

    def execute(self,params):
        sid=self._target(params)
        if not isinstance(params.get('revision'),str) or not isinstance(params.get('operationId'),str) or not params['operationId']:
            raise ModelError(400,'invalid_session_data','删除确认标识无效')
        if self._zcode(sid):return self._official('executeSessionDeletion',params)
        with self.storage.lock:
            current=self.preview(params)
            reason=current.get('blockedReason')
            if reason=='not-found' and current['completed']:
                return {'sessionId':sid,'status':'deleted','sessionIds':[sid],'retainedArtifacts':0}
            if current['revision']!=params['revision']:reason='changed'
            if reason:return {'sessionId':sid,'status':'blocked','sessionIds':[],'retainedArtifacts':0,'reason':reason}
            result=self.storage.purge_session_data({'sessionIds':[sid],'directories':[],
                'workspace':{'workspacePath':self.server.workspace.root}})
            if result['deleted']:
                return {'sessionId':sid,'status':'deleted','sessionIds':[row['sessionId'] for row in result['deleted']],'retainedArtifacts':0}
            kept=result['kept']
            return {'sessionId':sid,'status':'blocked' if kept else 'incomplete','sessionIds':[],
                'retainedArtifacts':0,'reason':kept[0]['reason'] if kept else result['failed'][0]['code'] if result['failed'] else 'unavailable'}
