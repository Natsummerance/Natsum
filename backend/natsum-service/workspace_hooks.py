"""Use the original ZCode review controller without starting any model turn."""
import copy
import re
import tempfile
import threading
from pathlib import Path

from native_control import ZCodeControl
from omlx import ModelError


REVIEW_COMMANDS=frozenset({'respondWorkspaceHookReview','toggleWorkspaceHookReviewItem',
    'revokeWorkspaceHookTrust','requestWorkspaceHookReview'})


def principal(account):
    return (account.get('origin'),account.get('userId')) if account else None


def enabled(server):
    return server.preferences.call({},server.history)['values'].get('gloom.hooksEnabled') is not False


def workspace_items(loaded):
    result=[]
    for hook in loaded.get('hooks',[]):
        info=hook.get('workspaceHook')
        if not info:continue
        path=Path(info.get('sourcePath',''))
        if path.name=='zcode.json' or (path.parent.name=='.zcode' and path.name=='config.json'):
            result.append(info)
    return result


def admission(loaded):
    if loaded.get('trustStoreCorrupt'):return None
    items=[item for item in workspace_items(loaded) if item.get('trustState')=='pending_trust'
           and item.get('configuredEnabled') and item.get('runtimeHooksEnabled')]
    if not items:return None
    return dict(workspaceIdentity=items[0]['workspaceIdentity'],bundleDigest=items[0]['bundleDigest'],pendingCount=len(items))


class Review:
    def __init__(self,manager,sid,identity):
        self.manager=manager
        self.sid=sid
        self.identity=identity
        self.pending=[]
        self.changed=threading.Condition()
        self.revision=0
        self.timer=None
        self.control=None
        server=manager.owner.server
        directory=Path(server.data_root)/'native-controls'
        directory.mkdir(mode=0o700,exist_ok=True)
        if directory.is_symlink():raise ModelError(403,'storage_symlink','审核目录不能是链接')
        self.profile=tempfile.TemporaryDirectory(prefix='hook-review-',dir=directory)
        try:
            self.control=ZCodeControl(server.data_root,server.workspace.root,self.notify,
                                      profile=self.profile.name,hook_session=sid)
            self.control.request('session/create',dict(sessionId=sid))
            self.control.request('v4/conversation/subscribe')
        except Exception:
            self.close()
            raise

    def notify(self,frame):
        if frame['method']!='v4/conversation/frame':return
        delivery=frame.get('params') or {}
        if delivery.get('topic')!='conversation/'+self.sid:return
        payload=(delivery.get('frame') or {}).get('payload') or {}
        for delta in payload.get('deltas',[]):
            patch=delta.get('patch') or {}
            if 'pendingInteractions' not in patch:continue
            with self.changed:
                self.pending=[item for item in patch['pendingInteractions'] if item.get('kind')=='workspaceHookReview'
                              and item.get('payload',{}).get('sessionId')==self.sid]
                self.revision+=1
                self.changed.notify_all()
            self.manager.owner.dirty.set()

    def command(self,envelope):
        before=self.revision
        result=self.control.request('v4/command',envelope)
        # V4 publishes the interaction delta separately from the command ACK.
        # Preserve its immutable generation and IDs for the Settings bindings.
        if result['status']=='accepted' and (envelope['type']!='revokeWorkspaceHookTrust' or self.pending):
            with self.changed:
                self.changed.wait_for(lambda:self.revision!=before and
                    (envelope['type']!='toggleWorkspaceHookReviewItem' or self.pending),timeout=.9)
        return result

    def idle(self):
        if self.timer:self.timer.cancel()
        def release():
            with self.manager.lock:
                if self.timer is threading.current_thread() and self.manager.reviews.get(self.sid) is self:
                    self.manager.discard(self.sid)
        self.timer=threading.Timer(600,release)
        self.timer.daemon=True
        self.timer.start()

    def close(self):
        if self.timer:self.timer.cancel()
        if self.control:self.control.close()
        self.profile.cleanup()


class Reviews:
    def __init__(self,owner):
        self.owner=owner
        self.lock=threading.RLock()
        self.reviews={}
        self.receipts={}
        self.admission=None

    def discard(self,sid):
        review=self.reviews.pop(sid,None)
        if review:review.close()

    def execute(self,envelope,identity,remote):
        body=envelope['payload']
        sid=envelope.get('sessionId')
        workspace=self.owner.server.workspace.root
        key=(identity,sid,envelope['commandId'])
        def failed(reason):
            return dict(commandId=key[2],status='failed',reasonCode='workspace_hooks_'+reason,
                        revisionAtDecision=self.owner.sequence)
        if (not isinstance(sid,str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,256}',sid) or
                body['sessionId']!=sid or body['workspaceIdentity']!=workspace or body.get('remoteSessionId')):
            return failed('snapshot_mismatch')
        if remote:return failed('require_trust_capable_host')
        with self.lock:
            if key in self.receipts:
                previous=self.receipts[key]
                return {**previous,'status':'duplicate'} if previous['status']=='accepted' else previous
            if self.owner.closed.is_set():return failed('require_trust_capable_host')
            if envelope['type']!='revokeWorkspaceHookTrust' and not enabled(self.owner.server):
                return failed('blocked_by_policy')
            loaded=self.owner._local('hooks','loadHooks',[dict(workspacePath=workspace,scope='all')])
            self.admission=admission(loaded)
            if loaded.get('trustStoreCorrupt'):return failed('trust_store_corrupt')
            if not any(item.get('bundleDigest')==body['bundleDigest'] for item in workspace_items(loaded)):
                return failed('snapshot_mismatch')
            if envelope['type']=='toggleWorkspaceHookReviewItem':
                config=Path(workspace)/'.zcode/config.json'
                if config.parent.is_symlink() or config.is_symlink():return failed('config_write_failed')
            review=self.reviews.get(sid)
            if review and (review.identity!=identity or review.control.dead.is_set() or
                    review.pending and review.pending[0]['payload']['bundleDigest']!=body['bundleDigest']):
                self.discard(sid)
                review=None
            if not review:
                if 'reviewFlowId' in body:return failed('review_superseded')
                if len(self.reviews)>=8:return failed('require_trust_capable_host')
                review=self.reviews[sid]=Review(self,sid,identity)
            revoked=False
            try:
                result=review.command(envelope)
                revoked=(envelope['type']=='revokeWorkspaceHookTrust' and result['status']=='accepted')
                self.receipts[key]=result
                if len(self.receipts)>512:self.receipts.pop(next(iter(self.receipts)))
                if result['status']=='accepted' and envelope['type']!='requestWorkspaceHookReview':
                    try:self.admission=admission(self.owner._local('hooks','loadHooks',[dict(workspacePath=workspace,scope='all')]))
                    except ModelError:self.admission=None
                return result
            finally:
                # Revocation can publish a fresh pending_trust frame before
                # or after the ACK. It never opens the next review implicitly.
                # A subsequent explicit request gets a new native generation.
                if review.pending and not revoked:review.idle()
                else:self.discard(sid)
                self.owner.dirty.set()


def manager(owner):
    with owner.lock:
        if not hasattr(owner,'workspace_reviews'):owner.workspace_reviews=Reviews(owner)
        return owner.workspace_reviews


def execute(owner,envelope,account,remote):
    return manager(owner).execute(envelope,principal(account),remote)


def projected(owner,sid):
    services=getattr(owner,'workspace_reviews',None)
    if not services:return None,[]
    with services.lock:
        review=services.reviews.get(sid)
        return copy.deepcopy(services.admission),copy.deepcopy(review.pending) if review else []


def attach(owner,params,loaded,account,mode):
    """A plain Settings read only consumes discovery, never creates a draft."""
    sid=params['sessionId']
    result={**loaded,'workspaceHookAdmission':None,'pendingInteractions':[]}
    if (not isinstance(sid,str) or not sid or params.get('workspacePath')!=owner.server.workspace.root or
            params.get('scope')=='user' or mode!='desktop-continuous'):return result
    services=manager(owner)
    with services.lock:
        services.admission=admission(loaded) if workspace_items(loaded) and enabled(owner.server) else None
        review=services.reviews.get(sid)
        if review and review.identity==principal(account):
            result['pendingInteractions']=copy.deepcopy(review.pending)
        result['workspaceHookAdmission']=services.admission
    return result


def close(owner):
    services=getattr(owner,'workspace_reviews',None)
    if services:
        with services.lock:
            for sid in list(services.reviews):services.discard(sid)
