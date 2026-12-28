"""Dispatch OpenAI-compatible traffic to the selected local model service."""
import threading
import re
import copy
from omlx import OmlxBridge,ModelError,ActiveRequest,MAX_REQUEST_IDS
from local_services import endpoint

def models_for(bridge, provider, model_id):
    """Do not wait for unrelated catalogues when a caller already has the exact model."""
    if (isinstance(bridge, LocalModelServices) and isinstance(provider, str) and provider
            and isinstance(model_id, str)):
        return bridge._catalog({(provider, model_id)})
    # Single-service bridges and unspecified providers retain their native lookup.
    return bridge.models()


def registered_model(bridge, provider, model_id, *, remote=False):
    """Accept custom IDs only from the host's current Registry, never from a caller's URL."""
    if not all(isinstance(v, str) and v.strip() for v in (provider, model_id)):
        return False
    if provider in ('oMLX', 'DeekSuck'):
        return True
    if remote or not isinstance(bridge, LocalModelServices):
        return False
    return any(item.get('provider') == provider and item.get('id') == model_id and item.get('service') == 'personal'
               for item in models_for(bridge, provider, model_id))


def known_models(bridge, selections):
    """Validate named rules in one pass per required source."""
    wanted = {(item['provider'], item['model']) for item in selections}
    if not bridge or not wanted:
        return set()
    rows = bridge._catalog(wanted) if isinstance(bridge, LocalModelServices) else bridge.models()
    return {(row['provider'], row['id']) for row in rows}


class LocalModelServices:
    def __init__(self,port,settings,catalog,policy):
        self.primary=OmlxBridge(port,settings,catalog,policy)
        self.splash=OmlxBridge(port,settings,catalog,policy)
        self.splash.service_name="splash"
        self.lock=threading.Lock()
        self.active={}
        self.seen=set()
        self.issues={}
        self.account_bridge=None
        self.account_enabled=False
        self.owner=None
        self.personal=None
    def for_account(self,account,token):
        scoped=copy.copy(self)
        scoped.account_enabled=account is not None
        scoped.account_bridge=None
        if account is not None and account._get(token):
            from deeksuck_models import DeekSuckModels
            scoped.account_bridge=DeekSuckModels(account,token)
        return scoped
    def for_pocket(self):
        scoped = copy.copy(self)
        scoped.owner = scoped.personal = None
        return scoped

    def _sources(self, providers):
        # Both native oMLX and the optional Splash endpoint advertise oMLX.
        # Keep the same precedence as the full picker, including personal IDs.
        if providers is None or 'oMLX' in providers:
            yield 'omlx', self.primary
            if endpoint("splash") is not None:
                yield 'splash', self.splash
        if self.account_bridge is not None and (providers is None or 'DeekSuck' in providers):
            yield 'deeksuck', self.account_bridge
        if self.owner is not None and (getattr(self.owner,'data_root',None) or getattr(self.owner,'local_features',None)):
            from provider_models import ProviderModels
            if self.personal is None:self.personal=ProviderModels(self.owner)
            yield 'personal', self.personal

    def models(self):
        return self._catalog(None)

    def _catalog(self, wanted):
        result={}
        issues={}
        providers = {provider for provider, _ in wanted} if wanted is not None else None
        for name, bridge in self._sources(providers):
            try:
                for model in bridge.models():
                    key=(model["provider"],model["id"])
                    if wanted is None or key in wanted:
                        result.setdefault(key,model)
            except ModelError as error:issues[name]=error.message
            if wanted is not None and wanted <= result.keys():
                break
        if wanted is None:
            self.issues=issues
        if not result and issues and (not self.account_enabled or 'deeksuck' in issues):
            raise ModelError(503,"local_models_unavailable","；".join(issues.values()))
        from pi_config import apply_client_policy
        native=[m for m in result.values() if m.get('service')!='personal']
        return apply_client_policy(native)+[m for m in result.values() if m.get('service')=='personal']

    def _resolve(self, provider, model_id):
        matches = [m for m in models_for(self, provider, model_id)
                   if m["id"] == model_id and (provider is None or m['provider'] == provider)]
        if len(matches)>1:raise ModelError(400,'ambiguous_model','请同时指定模型供应商')
        if not matches:raise ModelError(404,"model_unavailable","所选模型已从本地服务移除")
        return matches[0]

    def route_bridge(self,model,effort=None):
        """Use the exact catalog entry, including its account, for model-directed routing."""
        if model['service']=='personal':return self.personal.select(model['provider'],model['id'],effort)
        if model['service']=='deeksuck':
            if self.account_bridge is None:raise ModelError(401,'login_required','请先登录 DeekSuck 账号')
            return self.account_bridge
        return self.splash if model['service']=='splash' else self.primary
    def begin(self,params,*,route=None,provider=None):
        request_id=params.get("requestId")
        if not isinstance(request_id,str) or not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}",request_id):
            raise ModelError(400,"invalid_request","requestId 格式无效")
        pending=ActiveRequest()
        with self.lock:
            if request_id in self.seen:raise ModelError(409,"duplicate_request","requestId 已使用")
            if len(self.seen)>=MAX_REQUEST_IDS:raise ModelError(503,"request_capacity","本次服务会话的请求容量已达上限")
            self.seen.add(request_id)
            self.active[request_id]=(None,pending)
        try:
            model=self._resolve(provider,params.get("model"))
            bridge=self.route_bridge(model,params.get('effort'))
            active,payload=bridge.begin(params,route=route)
            active.provider=model['provider']
            active.model_bridge=bridge
            active.catalog_bridge=self
            with self.lock:
                if pending.cancelled.is_set():
                    active.cancel()
                    bridge.finish(request_id,active)
                    raise ModelError(409,"cancelled","已取消")
                self.active[request_id]=(bridge,active)
            return active,payload
        except BaseException:
            with self.lock:self.active.pop(request_id,None)
            raise
    def stream(self,request_id,active,payload):
        bridge=getattr(active,"model_bridge",None)
        if bridge is None:
            model=self._resolve(getattr(active,'provider',None),payload.get("model"))
            bridge=self.route_bridge(model,payload.get('reasoning_effort'))
        yield from bridge.stream(request_id,active,payload)
    def finish(self,request_id,active):
        with self.lock:item=self.active.pop(request_id,None)
        if item and item[0]:item[0].finish(request_id,active)
    def cancel(self,params):
        with self.lock:item=self.active.get(params.get("requestId"))
        if not item:raise ModelError(404,"request_not_found","任务已结束")
        if item[0] is None:
            item[1].cancel()
            return {"requestId":params["requestId"],"cancelled":True}
        return item[0].cancel(params)

