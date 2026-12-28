"""Associate this desktop with its configured DeekSuck account service."""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import secrets
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit,parse_qsl
from http.cookies import SimpleCookie

SITE_COOKIE = "deeksuck_session"
LOCAL_COOKIE = "natsum_deeksuck_session"
MAX_RESPONSE = 1024 * 1024
TTL_SECONDS = 7 * 24 * 60 * 60


def feedback_route(method,path):
    base='/api/harness/feedback'
    ident=r'[A-Za-z0-9_-]{1,128}'
    if method=='GET':return path in (base+'/capabilities',base+'/ticket') or re.fullmatch(base+'/ticket/'+ident,path) is not None
    if method=='POST':return path in (base+'/ticket',base+'/uploads') or re.fullmatch(base+r'/(?:ticket/'+ident+r'/message|uploads/'+ident+r'/(?:complete|abort))',path) is not None
    return False


class AuthError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


def get_cookie(header: str | None, name: str) -> str | None:
    if not header:
        return None
    found = []
    for part in header.split(";"):
        key, sep, value = part.strip().partition("=")
        if sep and key == name:
            found.append(value)
    if len(found) != 1 or not re.fullmatch(r"[A-Za-z0-9_.~=-]{1,4096}", found[0]):
        return None
    return found[0]


def public_user(value: object) -> dict:
    if not isinstance(value, dict) or not isinstance(value.get("id"), int) or isinstance(value.get("id"), bool) or not isinstance(value.get("username"), str):
        raise AuthError(502, "invalid_response", "本机账号服务响应无效")
    role = value.get("role")
    if role not in ("admin", "member") or not isinstance(value.get("enabled"), bool):
        raise AuthError(502, "invalid_response", "本机账号服务响应无效")
    return {"id": value["id"], "username": value["username"], "role": role, "enabled": value["enabled"]}


class DeekSuckBridge:
    def __init__(self, port: int):
        if not 1 <= port <= 65535:
            raise ValueError("DeekSuck port must be between 1 and 65535")
        self.port = port
        self.managed_url=None
        self.lock = threading.Lock()
        # Keyed by a one-way hash of our own opaque browser token, never persisted.
        self.sessions: dict[str, dict] = {}

    def target(self):
        from local_services import endpoint,parse_endpoint,settings
        cfg=settings()
        import os
        default_url=os.environ.get('NATSUM_DEEKSUCK_URL')
        if default_url and not cfg.get('deeksuckBaseUrl') and not cfg.get('deeksuckPort'):
            return parse_endpoint(default_url,allow_remote=True)
        if self.managed_url and not cfg.get("deeksuckBaseUrl") and not cfg.get("deeksuckPort"):
            return parse_endpoint(self.managed_url)
        return endpoint("deeksuck",self.port)

    def resource(self,token,path):
        if not isinstance(path,str) or not re.fullmatch(r"/api/recharge/orders/[a-zA-Z0-9_-]+/(qr|poster)",path):
            raise AuthError(400,"invalid_resource","本站资源地址无效")
        row=self._get(token)
        if not row:raise AuthError(401,"login_required","请先关联本机 Deeksuck 账号")
        from local_services import connection
        target=self.target();conn=connection(target,timeout=10)
        try:
            conn.request("GET",target["prefix"]+path,headers={"Cookie":SITE_COOKIE+"="+row["site_cookie"]})
            reply=conn.getresponse();content_type=(reply.getheader("Content-Type") or "").split(";")[0]
            value=reply.read(8*1024*1024+1)
            if reply.status!=200 or content_type not in ("image/png","image/jpeg","image/webp") or len(value)>8*1024*1024:
                raise AuthError(502,"resource_unavailable","本机账号图片暂不可用")
            return value,content_type
        finally:conn.close()

    def origin(self):
        return self.target()["url"]

    def site(self,token,params):
        if not isinstance(params,dict) or set(params)-{"path","method","body"}:
            raise AuthError(400,"invalid_request","本站接口字段无效")
        path=params.get("path","")
        if not isinstance(path,str) or len(path)>4096 or not path.startswith("/api/") or any(ord(c)<32 for c in path):
            raise AuthError(400,"invalid_request","本站接口地址无效")
        parsed=urlsplit(path)
        if parsed.netloc or parsed.scheme or parsed.fragment:
            raise AuthError(400,"invalid_request","本站接口地址无效")
        row=self._get(token)
        if not row:raise AuthError(401,"login_required","请先关联本机 Deeksuck 账号")
        result,_=self._request(params.get("method","GET"),path,params.get("body"),
            site_cookie=row["site_cookie"],csrf=row["csrf"])
        if parsed.path=="/api/overview":result["api_base_url"]=self.origin()+"/v1"
        return result

    def client_content(self,token,params):
        if not isinstance(params,dict) or set(params)-{'op','path','method','headers','body'}:
            raise AuthError(400,'invalid_request','客户端发布请求无效')
        if params=={'op':'info'}:
            version=json.loads((Path(__file__).resolve().parents[1]/'natsum-version.json').read_text())
            info,_=self._request('GET','/api/harness/client/info')
            origin=info.get('origin')
            parsed=urlsplit(origin) if isinstance(origin,str) else None
            if (parsed is None or parsed.scheme not in ('http','https') or not parsed.netloc
                    or parsed.username or parsed.password or parsed.path not in ('','/') or parsed.query or parsed.fragment):
                raise AuthError(502,'invalid_response','网站发布来源无效')
            return {'origin':origin.rstrip('/'),'appVersion':version['version']}
        path=params.get('path','');method=params.get('method','GET')
        if not isinstance(path,str) or len(path)>8192 or any(ord(c)<32 for c in path):
            raise AuthError(400,'invalid_request','客户端发布地址无效')
        parsed=urlsplit(path)
        allowed=(method=='GET' and parsed.path in ('/api/harness/client/configs','/api/harness/client/scenes','/api/harness/client/marketing/touch')) or (method=='POST' and parsed.path=='/api/harness/client/marketing/touch/action')
        if not allowed or parsed.scheme or parsed.netloc or parsed.fragment or params.get('op') is not None:
            raise AuthError(400,'unsupported','客户端发布操作不可用')
        extra=params.get('headers',{})
        if (not isinstance(extra,dict) or set(extra)-{'x-client-language','x-device-mid','x-gloom-app-version'}
                or any(not isinstance(value,str) or len(value)>512 or any(ord(c)<32 or ord(c)>126 for c in value) for value in extra.values())):
            raise AuthError(400,'invalid_request','客户端发布请求头无效')
        row=self._get(token)
        if method=='POST' and not row:raise AuthError(401,'login_required','请先登录 DeekSuck 账号')
        value,_=self._request(method,path,params.get('body'),
            site_cookie=row['site_cookie'] if row else None,csrf=row['csrf'] if row else None,extra_headers=extra)
        return value

    def feedback(self,token,params):
        if not isinstance(params,dict) or set(params)-{'path','method','body','headers'}:
            raise AuthError(400,'invalid_request','反馈请求无效')
        path=params.get('path','');method=params.get('method','GET')
        if not isinstance(path,str) or len(path)>8192 or any(ord(c)<32 for c in path):
            raise AuthError(400,'invalid_request','反馈地址无效')
        parsed=urlsplit(path)
        allowed=feedback_route(method,parsed.path)
        if not allowed or parsed.scheme or parsed.netloc or parsed.fragment:
            raise AuthError(400,'unsupported','反馈操作不可用')
        extra=params.get('headers',{})
        if (not isinstance(extra,dict) or set(extra)-{'content-type','accept-language','x-request-id','accept'}
                or any(not isinstance(value,str) or len(value)>512 or any(ord(c)<32 or ord(c)>126 for c in value) for value in extra.values())):
            raise AuthError(400,'invalid_request','反馈请求头无效')
        row=self._get(token)
        if not row and parsed.path!='/api/harness/feedback/capabilities':
            raise AuthError(401,'login_required','请先登录 DeekSuck 账号')
        value,_=self._request(method,path,params.get('body'),site_cookie=row['site_cookie'] if row else None,csrf=row['csrf'] if row else None,
                              extra_headers={key:value for key,value in extra.items() if key!='content-type'})
        return value

    def conversation_share(self,token,params):
        from share_routes import json_route,MAX_JSON
        if not isinstance(params,dict) or set(params)-{'path','method','body','headers'}:
            raise AuthError(400,'invalid_request','分享请求无效')
        path=params.get('path','');method=params.get('method','GET')
        if not isinstance(path,str) or len(path)>8192 or any(ord(c)<32 for c in path):
            raise AuthError(400,'invalid_request','分享地址无效')
        parsed=urlsplit(path)
        if not json_route(method,parsed.path) or parsed.scheme or parsed.netloc or parsed.fragment:
            raise AuthError(400,'unsupported','分享操作不可用')
        extra=params.get('headers',{})
        if (not isinstance(extra,dict) or set(extra)-{'content-type','accept-language','x-client-language','x-request-id','accept'}
                or any(not isinstance(value,str) or len(value)>512 or any(ord(c)<32 or ord(c)>126 for c in value) for value in extra.values())):
            raise AuthError(400,'invalid_request','分享请求头无效')
        from local_services import connection
        target=self.target();client=connection(target,timeout=90)
        row=self._get(token)
        headers={'Origin':target['scheme']+'://'+urlsplit(target['url']).netloc,'Accept':'application/json',
                 **{key:value for key,value in extra.items() if key!='content-type'}}
        if row:headers.update(Cookie=SITE_COOKIE+'='+row['site_cookie'],**{'X-CSRF-Token':row['csrf']})
        body=None
        if 'body' in params:
            body=json.dumps(params['body'],ensure_ascii=False).encode()
            if len(body)>MAX_JSON:raise AuthError(413,'share_request_too_large','分享请求超过容量')
            headers['Content-Type']='application/json'
        try:
            client.request(method,target['prefix']+path,body=body,headers=headers)
            response=client.getresponse();raw=response.read(MAX_JSON+1)
            if len(raw)>MAX_JSON:raise AuthError(502,'invalid_response','分享响应超过声明容量')
            try:value=json.loads(raw)
            except (ValueError,UnicodeError):raise AuthError(502,'invalid_response','分享响应格式无效') from None
            if not isinstance(value,dict):raise AuthError(502,'invalid_response','分享响应格式无效')
            # The original HttpClient needs its numeric 320x classification,
            # original status and rejection details, including failed replies.
            return {'status':response.status,'value':value}
        except (OSError,http.client.HTTPException) as error:
            raise AuthError(503,'share_unavailable','无法连接 DeekSuck 分享服务；没有自动重发') from error
        finally:client.close()

    def _request(self, method: str, path: str, payload: dict | None = None, *, site_cookie: str | None = None, csrf: str | None = None,extra_headers: dict | None = None) -> tuple[dict, str | None]:
        parsed=urlsplit(path)
        site_path=parsed.path
        allowed_site=(method=="GET" and site_path in ("/api/overview","/api/usage","/api/keys","/api/recharge","/api/harness/models"))
        allowed_site=allowed_site or (method=="POST" and re.fullmatch(r"/api/recharge/orders(?:/[a-zA-Z0-9_-]+/(?:submit|cancel))?",site_path) is not None)
        allowed_site=allowed_site or (method=='GET' and site_path in ('/api/harness/devices','/api/harness/desktop-status'))
        # API Key 管理（账号管理分栏 › API Keys）：列表/创建/撤销/人设绑定与角色、模型目录读取。
        allowed_site=allowed_site or (method=='GET' and site_path in ('/api/personas','/api/models'))
        allowed_site=allowed_site or (method=='POST' and site_path=='/api/keys')
        allowed_site=allowed_site or (method=='DELETE' and re.fullmatch(r'/api/keys/[A-Za-z0-9_-]+',site_path) is not None)
        allowed_site=allowed_site or (method=='PATCH' and re.fullmatch(r'/api/keys/[A-Za-z0-9_-]+/persona',site_path) is not None)
        allowed_site=allowed_site or (method=='POST' and site_path=='/api/harness/auxiliary/title')
        allowed_site=allowed_site or (method=='POST' and (site_path=='/api/harness/devices/register' or re.fullmatch(r'/api/harness/devices/[A-Za-z0-9_-]+/disable',site_path)))
        allowed_site=allowed_site or (method=='GET' and site_path in ('/api/harness/client/info','/api/harness/client/configs','/api/harness/client/scenes','/api/harness/client/marketing/touch')) or (method=='POST' and site_path=='/api/harness/client/marketing/touch/action')
        allowed_site=allowed_site or feedback_route(method,site_path)
        if not allowed_site and (method, path) not in {("GET", "/api/session"), ("POST", "/api/login"), ("POST", "/api/register"), ("POST", "/api/logout")}:
            raise AuthError(400, "unsupported", "账号操作不可用")
        target=self.target()
        host=urlsplit(target["url"]).netloc
        headers = {"Origin": f'{target["scheme"]}://{host}', "Accept": "application/json"}
        if extra_headers:headers.update(extra_headers)
        if site_cookie:
            headers["Cookie"] = f"{SITE_COOKIE}={site_cookie}"
        if csrf:
            headers["X-CSRF-Token"] = csrf
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        public = target['scheme']=='https' and target['host'] not in ('localhost','127.0.0.1','::1')
        metadata = public and method=='GET' and site_path in ('/api/session','/api/harness/models')
        # A mobile link may take more than ten seconds to return a login or
        # registration. Never replay those writes. Only retry a failed metadata
        # read, using the same verified endpoint and a fresh TLS connection.
        timeout = 75 if site_path=='/api/harness/auxiliary/title' else 10
        if metadata:
            timeout = 7 if site_path=='/api/harness/models' else 8
        elif public and method=='POST' and site_path in ('/api/login','/api/register','/api/harness/devices/register'):
            timeout = 24
        for attempt in range(2):
            try:
                return self._exchange(target,method,path,headers,body,timeout,allowed_site)
            except (OSError,http.client.HTTPException) as exc:
                if metadata and attempt==0 and isinstance(exc,(TimeoutError,ConnectionError,http.client.IncompleteRead)):
                    continue
                if path=='/api/register':
                    raise AuthError(503,'registration_unknown','注册结果尚未确认，请勿重复提交') from exc
                message = '无法连接 DeekSuck 账号服务' if public else '无法连接本机账号服务'
                raise AuthError(503,'account_unavailable',message) from exc

    def _exchange(self,target,method,path,headers,body,timeout,allowed_site):
        from local_services import connection
        conn = connection(target,timeout=timeout)
        try:
            try:conn.connect()
            except ConnectionRefusedError:
                conn.close()
                # 公网账号站点失联不能悄悄创建本地同名账号服务。
                if allowed_site or path=='/api/logout' or target['host'] not in ('localhost','127.0.0.1','::1'):
                    raise
                from embedded_deeksuck import prepare
                self.managed_url=prepare()
                target=self.target()
                headers["Origin"]=f'{target["scheme"]}://{urlsplit(target["url"]).netloc}'
                conn=connection(target,timeout=10)
                conn.connect()
            conn.request(method, target["prefix"]+path, body=body, headers=headers)
            response = conn.getresponse()
            raw = response.read(MAX_RESPONSE + 1)
            if len(raw) > MAX_RESPONSE:
                raise AuthError(502, "invalid_response", "本机账号服务响应过大")
            try:
                result = json.loads(raw)
            except (ValueError, UnicodeDecodeError) as exc:
                if response.status == 429:
                    raise AuthError(429, "account_rate_limited", "账号请求过于频繁，请稍后再试") from exc
                if response.status in (502,503,504):
                    raise AuthError(response.status, "account_unavailable", "DeekSuck 账号服务暂时不可用，请稍后再试") from exc
                raise AuthError(502, "invalid_response", "DeekSuck 账号服务响应无效") from exc
            if not isinstance(result, dict):
                raise AuthError(502, "invalid_response", "本机账号服务响应无效")
            if response.status < 200 or response.status >= 300:
                error = result.get("error") if isinstance(result.get("error"), dict) else {}
                code = error.get("code")
                if not isinstance(code, str) or not re.fullmatch(r"[a-z0-9_]{1,64}", code):
                    code = "account_error"
                detail=error.get("message")
                message = detail.strip()[:300] if isinstance(detail,str) and detail.strip() else "账号操作失败，请核对信息后重试"
                if code == "registration_unknown":
                    message = "注册结果尚未确认，请勿重复提交；请尝试登录或联系管理员"
                raise AuthError(response.status if 400 <= response.status <= 599 else 502, code, message)
            cookie = None
            for name, value in response.getheaders():
                if name.lower() != "set-cookie":
                    continue
                parsed = SimpleCookie()
                try:
                    parsed.load(value)
                except Exception:
                    continue
                if SITE_COOKIE in parsed:
                    candidate = parsed[SITE_COOKIE].value
                    if re.fullmatch(r"[A-Za-z0-9_.~=-]{1,4096}", candidate):
                        if cookie is not None:
                            raise AuthError(502, "invalid_response", "账号会话响应不唯一")
                        cookie = candidate
            return result, cookie
        finally:
            conn.close()

    def _validate_site_session(self, site_cookie: str) -> tuple[dict, str] | None:
        value, _ = self._request("GET", "/api/session", site_cookie=site_cookie)
        if value.get("authenticated") is False:
            return None
        csrf = value.get("csrf_token")
        if value.get("authenticated") is not True or not isinstance(csrf, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", csrf):
            raise AuthError(502, "invalid_response", "本机账号服务响应无效")
        user = public_user(value.get("user"))
        if not user["enabled"]:
            raise AuthError(403, "account_disabled", "账号不可用")
        return user, csrf

    def _store(self, site_cookie: str, user: dict, csrf: str, old_token: str | None) -> str:
        token = secrets.token_urlsafe(32)
        key = hashlib.sha256(token.encode()).hexdigest()
        now = time.monotonic()
        with self.lock:
            self.sessions = {k: v for k, v in self.sessions.items() if v["expires"] > now}
            if old_token:
                self.sessions.pop(hashlib.sha256(old_token.encode()).hexdigest(), None)
            if len(self.sessions) >= 1024:
                raise AuthError(503, "session_capacity", "本地账号会话数量已达上限")
            self.sessions[key] = {"origin": self.origin(), "site_cookie": site_cookie, "user": user, "csrf": csrf, "expires": now + TTL_SECONDS}
        return token

    def _get(self, token: str | None) -> dict | None:
        if token is None:
            return None
        key = hashlib.sha256(token.encode()).hexdigest()
        with self.lock:
            row = self.sessions.get(key)
            if row and (row["expires"] <= time.monotonic() or row.get("origin")!=self.origin()):
                self.sessions.pop(key, None)
                return None
            return dict(row) if row else None

    def _forget(self, token: str | None) -> None:
        if token:
            with self.lock:
                self.sessions.pop(hashlib.sha256(token.encode()).hexdigest(), None)

    def session(self, local_token: str | None, browser_site_cookie: str | None) -> tuple[dict, str | None]:
        stored = self._get(local_token)
        if stored and browser_site_cookie and browser_site_cookie!=stored['site_cookie']:
            self._forget(local_token)
            stored=None
        candidate = stored["site_cookie"] if stored else browser_site_cookie
        if candidate is None:
            # With neither a desktop session nor a website cookie there is
            # no identity to validate. Anonymous startup also works offline.
            from embedded_deeksuck import needs_setup
            return {"authenticated":False,"needsInitialization":bool(self.managed_url and self.origin()==self.managed_url and needs_setup())},None
        validated = self._validate_site_session(candidate)
        if validated is None:
            self._forget(local_token)
            return {"authenticated": False}, None
        user, csrf = validated
        if stored is None:
            local_token = self._store(candidate, user, csrf, local_token)
        else:
            with self.lock:
                key = hashlib.sha256(local_token.encode()).hexdigest()
                if key in self.sessions:
                    self.sessions[key].update(user=user, csrf=csrf)
            local_token = None  # Existing browser cookie is unchanged.
        return {"authenticated": True, "user": user}, local_token

    def login(self, payload: dict, old_token: str | None) -> tuple[dict, str]:
        if set(payload) != {"username", "password"} or not isinstance(payload.get("username"), str) or not 1 <= len(payload["username"]) <= 20 or not isinstance(payload.get("password"), str) or not 1 <= len(payload["password"]) <= 128:
            raise AuthError(400, "invalid_request", "请输入用户名和密码")
        value, site_cookie = self._request("POST", "/api/login", payload)
        if value.get("authenticated") is not True or not site_cookie:
            raise AuthError(502, "invalid_response", "账号登录响应无效")
        validated = self._validate_site_session(site_cookie)
        if validated is None:
            raise AuthError(502, "invalid_response", "账号会话未能验证")
        user, csrf = validated
        return {"authenticated": True, "user": user}, self._store(site_cookie, user, csrf, old_token)

    def register(self, payload: dict) -> dict:
        if set(payload) != {"username", "password", "invitation_code"} or not isinstance(payload.get("username"), str) or not 1 <= len(payload["username"]) <= 20 or not isinstance(payload.get("password"), str) or not 1 <= len(payload["password"]) <= 128 or not isinstance(payload.get("invitation_code"), str) or not 10 <= len(payload["invitation_code"].strip()) <= 80:
            raise AuthError(400, "invalid_request", "请填写用户名、密码和邀请码")
        result, _ = self._request("POST", "/api/register", payload)
        if result.get("success") is not True or not isinstance(result.get("username"), str):
            raise AuthError(502, "invalid_response", "注册结果无效，请勿重复提交")
        return {"success": True, "username": result["username"]}

    def logout(self, token: str | None) -> dict:
        stored = self._get(token)
        if not token:
            raise AuthError(401, "unauthorized", "Natsum 未关联账号")
        # Invalidate this desktop session immediately. The site already checks
        # the CSRF token and account status, so logout needs no extra /session.
        self._forget(token)
        unconfirmed = {"success": True, "site_logout_confirmed": False, "upstream_logout_confirmed": False}
        if not stored:
            return unconfirmed
        try:
            result, _ = self._request("POST", "/api/logout", {}, site_cookie=stored["site_cookie"],
                                      csrf=stored["csrf"])
        except AuthError as error:
            return {**unconfirmed, "site_status": error.status}
        if result.get("success") is not True:
            return unconfirmed
        if result.get("upstream_logout_confirmed") is False:
            return {"success": True, "upstream_logout_confirmed": False,
                    "upstream_status": result.get("upstream_status")}
        return {"success": True}
