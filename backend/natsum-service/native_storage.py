"""Storage ports for the original project-data/worktree services.

Only Natsum-owned profiles and its existing History/Runs owners are touched.
No actor or model is started by these operations. Callers serialize native
commands with purge through their service lock; Runs/actor locks also protect
the check → release → purge boundary against the ordinary chat route.
"""
from contextlib import ExitStack, nullcontext
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import threading
from uuid import uuid4

from native_projection import NativeProjection
from omlx import ModelError
from zcode_home import shared_plugin_link, _linked


def _inside(root, child):
    return Path(child).is_relative_to(Path(root))


def _bytes(path):
    """Actual regular-file bytes; symlinks are never followed or counted."""
    try:info=path.lstat()
    except FileNotFoundError:return 0
    if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400):return 0
    if stat.S_ISREG(info.st_mode):return info.st_size
    if not stat.S_ISDIR(info.st_mode):return 0
    return sum(_bytes(item) for item in path.iterdir())


def _owned_directory(base, path):
    """Reject a linked ancestor instead of following a profile outside its root."""
    base=Path(base).absolute();path=Path(path).absolute()
    if not path.is_relative_to(base) or path==base:
        raise ModelError(400,'invalid_storage_path','数据目录不属于本应用')
    current=base
    for part in ('',*path.relative_to(base).parts):
        if part:current=current/part
        try:info=current.lstat()
        except FileNotFoundError:continue
        if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400):
            raise ModelError(409,'storage_symlink','数据目录包含符号链接，未删除')
    return path


class NativeStorage:
    _lock_setup=threading.Lock()

    def __init__(self,server):
        self.server=getattr(server,'owner',server)
        with self._lock_setup:
            if not hasattr(self.server,'native_storage_lock'):self.server.native_storage_lock=threading.RLock()
            self.lock=self.server.native_storage_lock

    def _contexts(self):
        result=[self.server]
        contexts=getattr(self.server,'workspace_contexts',None)
        if contexts is not None:
            with contexts.lock:result.extend(contexts.contexts.values())
        return result

    @staticmethod
    def _workspace(value):
        if not isinstance(value,str) or not value or not Path(value).is_absolute() or '\0' in value:
            raise ModelError(400,'invalid_workspace','数据所属工作区无效')
        return str(Path(value).resolve())

    def _metadata(self):
        projection=NativeProjection(self.server)
        with projection._reader() as connection:
            rows=[] if not projection._table(connection,'history_sessions') else connection.execute(
                'SELECT workspace,session_id,turn_count,updated_at FROM history_sessions').fetchall()
            return [dict(row) for row in rows]

    def _context(self,workspace):
        return next((context for context in self._contexts() if context.workspace.root==workspace),None)

    def _known(self):
        facts={(row['workspace'],row['session_id']):row for row in self._metadata()}
        for context in self._contexts():
            service=vars(context).get('native_services')
            if service is not None:
                with service.lock:
                    for sid in service.sessions:facts.setdefault((context.workspace.root,sid),{'workspace':context.workspace.root,'session_id':sid})
            runs=vars(context).get('runs')
            if runs is not None:
                with runs.lock:
                    for row in runs.rows.values():facts.setdefault((context.workspace.root,row['sessionId']),{'workspace':context.workspace.root,'session_id':row['sessionId']})
        for bucket,sid,row in self._owners():
            workspace=row.get('workspacePath')
            if (isinstance(workspace,str) and Path(workspace).is_absolute()
                    and hashlib.sha256(workspace.encode()).hexdigest()[:24]==bucket):
                facts.setdefault((workspace,sid),{'workspace':workspace,'session_id':sid})
        return facts

    def _profile(self,workspace,sid):
        # runtime_context uses this exact layout; never derive a path from an
        # arbitrary native ID or inspect a standalone CLI's personal home.
        if not isinstance(sid,str) or re.fullmatch(r'[A-Za-z0-9_-]{1,256}',sid) is None:
            raise ModelError(409,'native_profile_id_unavailable','此旧会话未记录可安全定位的原生目录')
        base=Path(self.server.data_root)/'native-sessions'
        return _owned_directory(base,base/hashlib.sha256(workspace.encode()).hexdigest()[:24]/sid)

    def _memory(self,workspace):
        # Same local workspace key and original MemoryService path as the
        # scoped worker's NATSUM_PROJECT_MEMORY_ROOT. User project files stay.
        base=Path(workspace)/'.natsum'
        path=base/'memories/projects'/hashlib.sha256(workspace.encode()).hexdigest()[:12]/'memory'
        return _owned_directory(base,path)

    @staticmethod
    def _busy(actor):
        with actor.lock:
            return (not actor.ready.is_set() or bool((actor.actor_background or {}).get('active'))
                    or getattr(actor.resources.server,'model_active',0)>0
                    or bool(getattr(actor,'control_requests',{}))
                    or any(not row['settled'] or row.get('pending') for row in actor.requests.values()))

    def _actors(self):
        for context in self._contexts():
            pool=vars(context).get('native_actors')
            if pool is not None:
                with pool.lock:
                    yield context,pool,list(pool.actors.items())

    def _owners(self):
        """Only the command owner's small metadata file, never CLI transcripts."""
        base=Path(self.server.data_root)/'native-sessions'
        if not base.exists():return []
        result=[]
        for bucket in base.iterdir():
            if _linked(bucket) or not bucket.is_dir():continue
            for directory in bucket.iterdir():
                if _linked(directory) or not directory.is_dir():continue
                metadata=directory/'owner.json'
                if not metadata.exists():continue
                _owned_directory(base,metadata)
                if metadata.stat().st_size>1024*1024:raise ModelError(409,'native_owner_invalid','原生会话 owner 元数据过大')
                try:row=json.loads(metadata.read_text(encoding='utf-8'))
                except (ValueError,OSError) as error:raise ModelError(409,'native_owner_invalid','原生会话 owner 元数据不可用') from error
                if not isinstance(row,dict):raise ModelError(409,'native_owner_invalid','原生会话 owner 元数据格式无效')
                # Match only owner descriptors. Do not return/cache their model
                # config or read neighboring native session files.
                result.append((bucket.name,directory.name,{key:row[key] for key in ('parentSessionId','cwd','workspacePath') if key in row}))
        return result

    def release_sessions_under_directory(self,params):
        with self.lock:return self._release_sessions_under_directory(params)

    def _release_sessions_under_directory(self,params):
        directory=self._workspace(params.get('directory'))
        candidates=[];busy=set()
        for context,pool,actors in self._actors():
            for key,actor in actors:
                if actor.dead.is_set():continue
                service=vars(context).get('native_services')
                with getattr(service,'lock',nullcontext()):
                    descriptor=getattr(service,'sessions',{}).get(key[1],{})
                    known_cwd=descriptor.get('cwd')
                cwd=str(Path(known_cwd or actor.resources.context.get('workspace',key[0])).resolve())
                if not _inside(directory,cwd):continue
                if self._busy(actor):busy.add(key[1])
                else:candidates.append((pool,key,actor))
        # An in-flight route may have persisted its Run before its actor exists.
        for context in self._contexts():
            if not _inside(directory,context.workspace.root):continue
            runs=vars(context).get('runs')
            if runs is not None:
                with runs.lock:
                    busy.update(row['sessionId'] for row in runs.rows.values() if not row['done'] or row.get('background_active'))
        # A model route can be preparing before either Runs or an actor exists.
        bridge=getattr(self.server,'omlx',None)
        if bridge is not None:
            with bridge.lock:
                for request_id,active in bridge.active.items():
                    runtime=getattr(active,'runtime_context',None) or {}
                    cwd=runtime.get('workspace')
                    if isinstance(cwd,str) and _inside(directory,str(Path(cwd).resolve())):
                        busy.add(runtime.get('sessionId',request_id))
        released=set()
        if busy:return {'released':[],'busy':sorted(busy)}
        for pool,key,actor in candidates:
            with pool.lock:
                if pool.actors.get(key) is not actor:continue
                if self._busy(actor):busy.add(key[1]);continue
                actor.close();pool.actors.pop(key,None);released.add(key[1])
        return {'released':sorted(released),'busy':sorted(busy)}

    def _params(self,params):
        ids=params.get('sessionIds');directories=params.get('directories')
        if not isinstance(ids,list) or len(ids)>10000 or any(not isinstance(sid,str) or not sid or len(sid)>256 for sid in ids):
            raise ModelError(400,'invalid_session_data','会话数据参数无效')
        if not isinstance(directories,list) or len(directories)>1000 or any(not isinstance(row,dict) or row.get('workspaceIdentity') for row in directories):
            raise ModelError(400,'invalid_session_data','目录数据参数无效')
        paths=[self._workspace(row.get('workspacePath')) for row in directories]
        return list(dict.fromkeys(ids)),list(dict.fromkeys(paths))

    def measure_session_data(self,params):
        ids,paths=self._params(params);facts=self._known();sessions=[]
        for sid in ids:
            matches=[workspace for workspace,value in facts if value==sid]
            if len(matches)>1:raise ModelError(409,'ambiguous_session','同一会话标识存在于多个工作区')
            if matches:self._shared_links(self._profile(matches[0],sid))
            sessions.append({'sessionId':sid,'bytes':_bytes(self._profile(matches[0],sid)) if matches else 0})
        return {'sessions':sessions,'memory':[{'workspacePath':path,'bytes':_bytes(self._memory(path))} for path in paths]}

    def _shared_links(self,path):
        links=[]
        def visit(item):
            try:info=item.lstat()
            except FileNotFoundError:return
            if (stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & 0x400):
                identity=shared_plugin_link(self.server.data_root,item)
                if identity is None:raise ModelError(409,'storage_symlink','会话数据包含未知链接，未删除')
                links.append({'path':str(item.relative_to(path)),**{key:str(value) for key,value in identity.items()}})
            elif stat.S_ISDIR(info.st_mode):
                for child in sorted(item.iterdir()):visit(child)
        visit(path)
        return links

    def _referenced(self,workspace,sid,scope):
        # Native cross-GUI forks are registered by the command owner. All
        # intra-CLI subagents live inside their parent's owned profile.
        for context in self._contexts():
            service=vars(context).get('native_services')
            if service is not None:
                with service.lock:
                    if any(row.get('parentSessionId')==sid and (context.workspace.root,child) not in scope
                           for child,row in service.sessions.items()):return True
        scope_profiles={(hashlib.sha256(path.encode()).hexdigest()[:24],child) for path,child in scope}
        if any(row.get('parentSessionId')==sid and (bucket,child) not in scope_profiles for bucket,child,row in self._owners()):return True
        return False

    def purge_session_data(self,params):
        with self.lock:return self._purge_session_data(params)

    def _purge_session_data(self,params):
        ids,paths=self._params(params)
        target=params.get('workspace',{})
        if not isinstance(target,dict) or target.get('workspaceIdentity'):
            raise ModelError(400,'invalid_workspace','数据所属工作区无效')
        workspace=self._workspace(target.get('workspacePath'))
        facts=self._known();scope={(workspace,sid) for sid in ids}
        result={'deleted':[],'kept':[],'failed':[],'memory':[]}
        context=self._context(workspace)
        service=vars(context).get('native_services') if context is not None else None
        runs=vars(context).get('runs') if context is not None else None
        pool=vars(context).get('native_actors') if context is not None else None
        with ExitStack() as stack:
            for lock in (getattr(service,'lock',None),getattr(runs,'lock',None),getattr(pool,'lock',None)):
                if lock is not None:stack.enter_context(lock)
            for sid in ids:
                actors=[] if pool is None else [(key,actor) for key,actor in pool.actors.items() if key[:2]==(workspace,sid)]
                if (runs is not None and runs.has_active(sid)) or any(self._busy(actor) for _,actor in actors):
                    result['kept'].append({'sessionId':sid,'reason':'running'});continue
                if self._referenced(workspace,sid,scope):
                    result['kept'].append({'sessionId':sid,'reason':'referenced'});continue
                try:
                    path=self._profile(workspace,sid)
                    if (workspace,sid) not in facts and path.exists():
                        raise ModelError(409,'session_owner_unknown','未确认此目录的会话 owner')
                    owned_links=self._shared_links(path)
                    for key,actor in actors:actor.close();pool.actors.pop(key,None)
                    history=getattr(self.server,'history',None)
                    if history is None:raise ModelError(503,'history_unavailable','会话存储不可用')
                    fact=facts.get((workspace,sid),{})
                    deleted=history.exchange({'id':uuid4().hex,'op':'purgeOwned','workspace':workspace,'sessionId':sid,'dataRoot':str(self.server.data_root),
                        'expectedTurnCount':fact.get('turn_count'),'expectedUpdatedAt':fact.get('updated_at'),'ownedLinks':owned_links})
                    if runs is not None:runs.forget(deleted['removedRunIds'])
                    if service is not None:
                        service.sessions.pop(sid,None)
                        if hasattr(service,'_changed'):service._changed(sid,'delete')
                    result['deleted'].append({'sessionId':sid,'bytes':deleted['ownedBytes']})
                except (OSError,ModelError) as error:
                    result['failed'].append({'sessionId':sid,'code':getattr(error,'code',None) or 'session_purge_failed'})
            if not result['kept'] and not result['failed']:
                for path in paths:
                    try:
                        directory=self._memory(path);size=_bytes(directory)
                        if directory.exists():shutil.rmtree(directory)
                        result['memory'].append({'workspacePath':path,'bytes':size})
                    except (OSError,ModelError) as error:
                        result['failed'].append({'workspacePath':path,'code':getattr(error,'code',None) or 'memory_purge_failed'})
        return result
