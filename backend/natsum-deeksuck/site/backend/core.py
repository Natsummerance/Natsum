"""Version-pinned New API dashboard client; upstream tokens stay in the BFF."""
import asyncio
import time
import weakref

import httpx


class CoreError(Exception):
    def __init__(self, message, status=400, code="upstream_error", extra=None):
        super().__init__(message)
        self.message, self.status, self.code, self.extra = message, status, code, extra or {}


def unpack(response):
    try:
        data = response.json()
    except ValueError:
        # New API can reject requests before its JSON handlers run.
        if response.status_code == 429:
            raise CoreError("账号服务请求过于频繁，请稍后再试", 429, "account_rate_limited") from None
        raise CoreError("账号服务暂时无法响应", 502, "invalid_upstream_response")
    if response.is_error or (isinstance(data, dict) and data.get("success") is False):
        code = data.get("code", "upstream_error") if isinstance(data, dict) else "upstream_error"
        message = data.get("message", "请求未完成") if isinstance(data, dict) else "请求未完成"
        raise CoreError(str(message)[:300], response.status_code if response.is_error else 400, code)
    return data.get("data", data) if isinstance(data, dict) else data


class Core:
    def __init__(self, store, base_url="http://127.0.0.1:3030", transport=None):
        self.store = store
        self.base_url = base_url.rstrip("/")
        self.client = httpx.AsyncClient(base_url=self.base_url, transport=transport,
            timeout=httpx.Timeout(20, connect=3), trust_env=False, follow_redirects=False)
        self.refresh_locks = weakref.WeakValueDictionary()
        self.mutation_locks = weakref.WeakValueDictionary()

    async def close(self):
        await self.client.aclose()

    def headers(self, session=None):
        # An explicit Cookie header prevents the shared client's response cookie
        # jar from becoming an implicit authentication channel between users.
        headers = {"Cookie": "", "Accept": "application/json"}
        if session:
            payload = session["payload"]
            headers["Authorization"] = "Bearer " + payload["access_token"]
            if payload.get("refresh_cookie"):
                headers["Cookie"] = "new_api_refresh=" + payload["refresh_cookie"]
            sid = (payload.get("session") or {}).get("id") or (payload.get("session") or {}).get("sid")
            if sid:
                headers["X-Auth-Session"] = str(sid)
        return headers

    async def login(self, username, password):
        response = await self.client.post("/api/user/login", json={"username": username, "password": password},
                                          headers=self.headers())
        data = unpack(response)
        if not isinstance(data, dict) or not data.get("access_token") or not isinstance(data.get("user"), dict):
            raise CoreError("此账号需要完成额外登录验证", 401, "login_verification_required")
        return {"access_token": data["access_token"], "access_expires_at": data.get("access_expires_at", 0),
                "refresh_cookie": response.cookies.get("new_api_refresh", ""),
                "session": data.get("session", {}), "user": data["user"]}

    async def refresh(self, session):
        requested_token = session["payload"]["access_token"]
        lock = self.refresh_locks.setdefault(session["sid"], asyncio.Lock())
        async with lock:
            current = self.store.session_by_hash(session["sid"])
            if current:
                session["payload"] = current["payload"]
                if current["payload"]["access_token"] != requested_token:
                    return
            response = await self.client.post("/api/user/auth/refresh", headers=self.headers(session))
            data = unpack(response)
            if not data.get("access_token"):
                raise CoreError("登录已过期，请重新登录", 401, "unauthorized")
            session["payload"].update(access_token=data["access_token"],
                                      access_expires_at=data.get("access_expires_at", 0),
                                      user=data.get("user", session["payload"]["user"]),
                                      session=data.get("session", session["payload"].get("session", {})))
            cookie = response.cookies.get("new_api_refresh")
            if cookie:
                session["payload"]["refresh_cookie"] = cookie
            self.store.save_session(session)

    async def call(self, method, path, session=None, *, payload=None, params=None, proof=None):
        headers = self.headers(session)
        if proof:
            headers["X-Security-Proof"] = proof
        response = await self.client.request(method, path, headers=headers, json=payload, params=params)
        if response.status_code == 401 and session and session["payload"].get("refresh_cookie"):
            await self.refresh(session)
            headers = self.headers(session)
            if proof:
                headers["X-Security-Proof"] = proof
            response = await self.client.request(method, path, headers=headers, json=payload, params=params)
        return unpack(response)

    async def self(self, session):
        user = await self.call("GET", "/api/user/self", session)
        if int(user.get("status", 1)) != 1:
            raise CoreError("账号已停用", 403, "account_disabled")
        self.store.save_session_user(session, user)
        return user

    @staticmethod
    def items(data):
        if isinstance(data, list):
            return data
        return data.get("items", []) if isinstance(data, dict) else []

    async def keys(self, session):
        return self.items(await self.call("GET", "/api/token/", session, params={"p": 0, "page_size": 100}))

    async def create_key(self, session, name, quota, models, expires_at=-1, internal=False, unlimited=None):
        user_id = int(session["payload"]["user"]["id"])
        lock = self.mutation_locks.setdefault(user_id, asyncio.Lock())
        async with lock:
            before = {int(x["id"]) for x in await self.keys(session)}
            body = {"name": name, "expired_time": expires_at, "remain_quota": int(quota),
                    "unlimited_quota": bool(internal) if unlimited is None else bool(unlimited), "model_limits_enabled": bool(models),
                    "model_limits": ",".join(models), "allow_ips": "", "group": "default",
                    "cross_group_retry": False, "allow_user_quota_query": True}
            await self.call("POST", "/api/token/", session, payload=body)
            rows = [x for x in await self.keys(session) if int(x["id"]) not in before and x.get("name") == name]
            if len(rows) != 1:
                raise CoreError("密钥已提交，请刷新列表确认，勿重复创建", 409, "key_creation_uncertain")
            item = rows[0]
            revealed = await self.call("POST", f"/api/token/{item['id']}/key", session)
            key = revealed.get("key") if isinstance(revealed, dict) else revealed
            if not isinstance(key, str) or len(key) < 20:
                raise CoreError("密钥领取失败，请在后台核对", 502, "key_reveal_failed")
            if not key.startswith("sk-"):
                key = "sk-" + key
            self.store.record_key(item, key, user_id, internal)
            return item, key
