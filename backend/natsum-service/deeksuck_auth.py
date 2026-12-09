"""Optional server-side association with one fixed loopback DeekSuck site."""
from __future__ import annotations

import hashlib
import http.client
import json
import re
import secrets
import threading
import time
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
        self.lock = threading.Lock()
        # Keyed by a one-way hash of our own opaque browser token, never persisted.
        self.sessions: dict[str, dict] = {}

    def _request(self, method: str, path: str, payload: dict | None = None, *, site_cookie: str | None = None, csrf: str | None = None) -> tuple[dict, str | None]:
        if (method, path) not in {("GET", "/api/session"), ("POST", "/api/login"), ("POST", "/api/register"), ("POST", "/api/logout")}:
            raise AuthError(400, "unsupported", "账号操作不可用")
        host = f"127.0.0.1:{self.port}"
        headers = {"Host": host, "Origin": f"http://{host}", "Accept": "application/json"}
        if site_cookie:
            headers["Cookie"] = f"{SITE_COOKIE}={site_cookie}"
        if csrf:
            headers["X-CSRF-Token"] = csrf
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            conn.request(method, path, body=body, headers=headers)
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
                message = "账号操作失败，请核对信息后重试"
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
            self.sessions[key] = {"site_cookie": site_cookie, "user": user, "csrf": csrf, "expires": now + TTL_SECONDS}
        return token

    def _get(self, token: str | None) -> dict | None:
        if token is None:
            return None
        key = hashlib.sha256(token.encode()).hexdigest()
        with self.lock:
            row = self.sessions.get(key)
            if row and row["expires"] <= time.monotonic():
                self.sessions.pop(key, None)
                return None
            return dict(row) if row else None

    def _forget(self, token: str | None) -> None:
        if token:
            with self.lock:
                self.sessions.pop(hashlib.sha256(token.encode()).hexdigest(), None)

    def session(self, local_token: str | None, browser_site_cookie: str | None) -> tuple[dict, str | None]:
        stored = self._get(local_token)
        candidate = stored["site_cookie"] if stored else browser_site_cookie
        if candidate is None:
            return {"authenticated": False}, None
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
