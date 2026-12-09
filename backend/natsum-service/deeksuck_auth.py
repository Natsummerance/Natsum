"""Optional server-side association with one fixed loopback DeekSuck site."""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import secrets
import threading
import time
from urllib.parse import urlsplit,parse_qsl
from http.cookies import SimpleCookie

SITE_COOKIE = "deeksuck_session"
LOCAL_COOKIE = "natsum_deeksuck_session"
MAX_RESPONSE = 1024 * 1024
TTL_SECONDS = 7 * 24 * 60 * 60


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

    def _request(self, method: str, path: str, payload: dict | None = None, *, site_cookie: str | None = None, csrf: str | None = None) -> tuple[dict, str | None]:
        parsed=urlsplit(path)
        site_path=parsed.path
        allowed_site=(method=="GET" and site_path in ("/api/overview","/api/usage","/api/keys","/api/recharge","/api/harness/models"))
        allowed_site=allowed_site or (method=="POST" and re.fullmatch(r"/api/recharge/orders(?:/[a-zA-Z0-9_-]+/(?:submit|cancel))?",site_path) is not None)
        allowed_site=allowed_site or (method=='GET' and site_path=='/api/harness/devices')
        allowed_site=allowed_site or (method=='POST' and site_path=='/api/harness/auxiliary/title')
        allowed_site=allowed_site or (method=='POST' and (site_path=='/api/harness/devices/register' or re.fullmatch(r'/api/harness/devices/[A-Za-z0-9_-]+/disable',site_path)))
        if not allowed_site and (method, path) not in {("GET", "/api/session"), ("POST", "/api/login"), ("POST", "/api/register"), ("POST", "/api/logout")}:
            raise AuthError(400, "unsupported", "账号操作不可用")
        from local_services import endpoint,connection
        target=self.target()
        host=urlsplit(target["url"]).netloc
        headers = {"Origin": f'{target["scheme"]}://{host}', "Accept": "application/json"}
        if site_cookie:
            headers["Cookie"] = f"{SITE_COOKIE}={site_cookie}"
        if csrf:
            headers["X-CSRF-Token"] = csrf
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        conn = connection(target,timeout=75 if site_path=='/api/harness/auxiliary/title' else 10)
        try:
            try:conn.connect()
            except ConnectionRefusedError:
                conn.close()
                # 公网账号站点失联不能悄悄创建本地同名账号服务。
                if allowed_site or target['host'] not in ('localhost','127.0.0.1','::1'):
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
                raise AuthError(502, "invalid_response", "本机账号服务响应无效") from exc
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
        except (OSError, http.client.HTTPException) as exc:
            code = "registration_unknown" if path == "/api/register" else "account_unavailable"
            message = "注册结果尚未确认，请勿重复提交" if path == "/api/register" else "无法连接本机账号服务"
            raise AuthError(503, code, message) from exc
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
            self._request("GET","/api/session")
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
        if not stored:
            raise AuthError(401, "unauthorized", "Natsum 未关联账号")
        validated = self._validate_site_session(stored["site_cookie"])
        if validated is None:
            self._forget(token)
            return {"success": True}
        _user, csrf = validated
        result, _ = self._request("POST", "/api/logout", {}, site_cookie=stored["site_cookie"], csrf=csrf)
        if result.get("success") is not True:
            raise AuthError(502, "logout_unconfirmed", "退出结果尚未确认")
        self._forget(token)
        return {"success": True}
