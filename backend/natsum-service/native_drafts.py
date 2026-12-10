"""Official model-free session creation and first execution's storage binding."""
import copy
import json
import os
from pathlib import Path
from uuid import uuid4
from native_admission import admit
from native_control import ZCodeControl
from native_storage import NativeStorage
from omlx import ModelError


def create_unbound(services, params, sid, *, wire=None):
    server=services.server
    if not isinstance(sid,str) or not sid or any(character not in 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-' for character in sid):
        raise ModelError(400,'invalid_session','原生会话标识无效')
    imported=params.get('importedHistory')
    if imported is not None:
        imported=services._local('nativeProtocol','validateImport',[imported])
        for artifact in imported.get('provenance',{}).get('installedArtifacts',[]):
            path=Path(artifact['workspaceRelativePath'])
            if path.is_absolute() or not (Path(server.workspace.root)/path).resolve().is_relative_to(Path(server.workspace.root)):
                raise ModelError(403,'artifact_outside_workspace','导入附件必须保留在当前工作区内')
    profile=services.descriptor_root/sid/'zcode/native-state/unbound'
    with admit(server,sid,cwd=server.workspace.root), NativeStorage(server).lock:
        if sid in services.sessions:
            raise ModelError(409,'session_already_exists','此会话已经存在，未覆盖原生账本')
        control=ZCodeControl(server.data_root,server.workspace.root,lambda _frame:None,
                             profile=profile,read_only=True,allow_creation=True)
        try:
            body=copy.deepcopy(wire) if wire is not None else {
                'sessionId':sid,'workspace':{'workspacePath':server.workspace.root,'workspaceKey':server.workspace.root},
                'persistence':params.get('persistence','immediate'),'titleGenerationEnabled':False,
                **({'mode':params['mode']} if params.get('mode') else {}),
                **({'importedHistory':imported} if imported is not None else {})}
            body['sessionId']=sid
            snapshot=control.request('session/create',body)
            header=snapshot['session'];native_sid=header['sessionId']
            metadata={'executor':'zcode','createdAt':header['createdAt'],'closed':False,'workspacePath':server.workspace.root,
                      'cwd':server.workspace.root,'nativeSessionId':native_sid,'nativeUnboundProfile':True,'persistence':params.get('persistence','immediate')}
            if imported is not None:
                metadata.update(nativeImported=True,importedHistorySource=imported['source'],
                    nativeImportDigest=__import__('hashlib').sha256(json.dumps(imported,sort_keys=True,separators=(',',':'),ensure_ascii=False).encode()).hexdigest())
            with services.lock:
                services.sessions[sid]=metadata
                services._write_descriptor(sid)
            state=profile/'session.json'
            with os.fdopen(os.open(state,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600),'w') as stream:
                json.dump({'sessionId':native_sid,**({'nativeImported':True} if imported is not None else {})},stream)
            if imported is not None:
                rows=control.request('v4/conversation/rowsRange',{'workspace':header['workspace'],'sessionId':native_sid,'limit':200,'clientMode':'desktop-continuous'})
                # A bounded cache may be incomplete; the canonical RPC remains
                # available for full paging and the native ledger is untouched.
                services.cache_native_snapshot(sid,snapshot,conversation_rows=rows if not rows.get('hasMore') else None)
            services._changed(sid,'state')
            return snapshot
        finally:
            control.close()


def bind_unbound(services,sid,destination):
    """Move the existing owned ledger exactly once; never manufacture a turn."""
    descriptor=services.sessions.get(sid,{})
    if not descriptor.get('nativeUnboundProfile'):
        return
    source=services.descriptor_root/sid/'zcode/native-state/unbound'
    with NativeStorage(services.server).lock,services.lock:
        if source.is_symlink() or destination.is_symlink() or destination.exists():
            raise ModelError(409,'native_storage_binding_conflict','未绑定账本与目标身份目录冲突，未覆盖或丢弃会话')
        destination.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        # The owned plugin link is absolute; migration preserves its target.
        os.replace(source,destination)
        descriptor['nativeUnboundProfile']=False
        services._write_descriptor(sid)
