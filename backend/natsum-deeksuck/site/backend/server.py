"""Same-origin member/admin BFF; only this listener is a Tunnel origin."""
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import mimetypes
import os
from pathlib import Path
import secrets
import tempfile
import time
import weakref
from uuid import uuid4, UUID

import httpx
from fastapi import FastAPI, Request, UploadFile, File, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .core import Core, CoreError
from .storage import Store, digest, stamp
from .token_policy import verify_token, TokenPolicyError
from .frontend import entrypoint, cache_policy
from .member_storage import require_storage

ROOT = Path(__file__).resolve().parents[2]
PROJECT = Path(__file__).resolve().parents[1]
DEFAULT_STATE = Path.home() / '.local/share/Natsum/deeksuck'
CREDIT_UNITS = 1000
COOKIE = 'deeksuck_session'
MAX_JSON = 16 * 1024 * 1024
MAX_UPLOAD = 20 * 1024 * 1024
# Only capabilities already recorded in the workspace's own short acceptance.
VISION_MODELS = {'glimmer15-atomicchat-q8', '27b-heretic'}


def units(value, positive=False):
    try:
        d = Decimal(str(value))
        if not d.is_finite() or abs(d) > Decimal('1000000000') or (positive and d <= 0):
            raise ValueError()
        scaled = d * CREDIT_UNITS
        if scaled != scaled.to_integral_value():
            raise ValueError()
        return int(scaled)
    except (ValueError, InvalidOperation, TypeError):
        raise CoreError('额度最多保留三位小数，且须在允许范围内', 422, 'invalid_credits')


def credits(value):
    return float(Decimal(int(value or 0)) / CREDIT_UNITS)


async def body(request):
    raw = bytearray()
    async for part in request.stream():
        if len(raw) + len(part) > MAX_JSON:
            raise CoreError('请求内容过大', 413, 'request_too_large')
        raw.extend(part)
    try:
        result = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise CoreError('请求格式不正确', 400, 'invalid_json')
    if not isinstance(result, dict):
        raise CoreError('请求格式不正确', 400, 'invalid_json')
    return result


def public_user(user):
    return {'id': int(user['id']), 'username': user['username'],
            'role': 'admin' if int(user.get('role', 1)) >= 10 else 'member',
            'enabled': int(user.get('status', 1)) == 1,
            'credits': credits(user.get('quota')), 'used_credits': credits(user.get('used_quota'))}


class Gateway:
    def __init__(self, state, core_url, adapter_url, core_transport=None, adapter_transport=None):
        self.state = Path(state)
        self.local_auxiliary = core_transport is None and adapter_transport is None
        self.store = Store(self.state / 'gateway')
        self.core = Core(self.store, core_url, core_transport)
        self.adapter_url = adapter_url.rstrip('/')
        self.adapter = httpx.AsyncClient(base_url=self.adapter_url, transport=adapter_transport,
                                       timeout=httpx.Timeout(20, connect=3), trust_env=False)
        self.locks = weakref.WeakValueDictionary()
        self.member_lock = asyncio.Lock()
        self.attempts = {}
        self.models_cache = (0, None)
        self.active_chat_owners = set()
        self.active_chat_counts = {}
        self.active_chat_results = {}
        self.title_tasks = set()
        self.compacting = set()
        self.active_mutations = 0



    async def member(self, request, admin=False):
        session = self.store.session(request.cookies.get(COOKIE))
        if not session:
            raise CoreError('请先登录', 401, 'unauthorized')
        user = await self.core.self(session)
        if admin and int(user.get('role', 1)) < 10:
            raise CoreError('此操作仅管理员可用', 403, 'forbidden')
        request.state.session = session
        request.state.user = user
        return session, user

    def allow_mutation(self, request):
        host = request.headers.get('host', '').lower()
        origin = request.headers.get('origin')
        expected = {'http://' + host, 'https://' + host}
        if origin and origin not in expected:
            raise CoreError('请求来源不匹配', 403, 'origin_rejected')
        if request.url.path.startswith('/internal/media-plugin/'):
            # A distinct channel secret and loopback peer are checked in tasks.py;
            # this is never authenticated by a browser cookie or member API Key.
            return
        if request.url.path.startswith('/v1/'):
            if request.cookies.get(COOKIE):
                raise CoreError('API 调用请使用 API Key', 403, 'use_bearer_key')
            return
        if request.url.path in {'/api/login', '/api/register'}:
            if request.headers.get('sec-fetch-site') == 'cross-site':
                raise CoreError('请求来源不匹配', 403, 'origin_rejected')
            return
        session = self.store.session(request.cookies.get(COOKIE))
        if not session:
            raise CoreError('请先登录', 401, 'unauthorized')
        if not hmac.compare_digest(request.headers.get('x-csrf-token', ''), session['csrf']):
            raise CoreError('页面验证已过期，请刷新后重试', 403, 'csrf_rejected')





def create_app(*, state=None, core_url=None, adapter_url=None, core_transport=None, adapter_transport=None):
    gateway = Gateway(state or os.getenv('DEEKSUCK_STATE', str(DEFAULT_STATE)),
                      core_url or os.getenv('DEEKSUCK_CORE_URL', 'http://127.0.0.1:3030'),
                      adapter_url or os.getenv('DEEKSUCK_ADAPTER_URL', 'http://127.0.0.1:8801'),
                      core_transport, adapter_transport)

    @asynccontextmanager
    async def lifespan(app):
        lock_path = gateway.state / 'gateway/listener.lock'
        descriptor = os.open(lock_path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(descriptor)
            raise RuntimeError('Another DeekSuck gateway owns this private state') from None
        try:
            gateway.store.archive_existing()
            gateway.store.mark_interrupted_requests()
            # Natsum owns only the account ledger; media upkeep belongs to the main harness.
            yield
            running = list(getattr(app.state, 'producers', set()) | getattr(gateway, 'media_producers', set()) | getattr(gateway, "speech_tasks", set()) | gateway.title_tasks)
            if running:
                await asyncio.wait(running, timeout=10)
        finally:
            if 'catalog_upkeep' in locals():
                catalog_upkeep.cancel()
                await asyncio.gather(catalog_upkeep, return_exceptions=True)
            if 'upkeep' in locals():
                upkeep.cancel()
                await asyncio.gather(upkeep, return_exceptions=True)
            await gateway.core.close()
            await gateway.adapter.aclose()
            # Closing the private handle releases the native lease on either OS.
            os.close(descriptor)

    app = FastAPI(title='DeekSuck', docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.gateway = gateway
    from .body_limit import BodyLimit
    app.add_middleware(BodyLimit)

    @app.exception_handler(CoreError)
    async def core_error(_request, error):
        return JSONResponse({'error': {'code': error.code, 'message': error.message, **error.extra}},
                            status_code=error.status)

    @app.exception_handler(httpx.HTTPError)
    async def connectivity_error(_request, _error):
        return JSONResponse({'error': {'code': 'account_service_unavailable', 'message': '账号服务暂时不可用'}},
                            status_code=503)

    @app.exception_handler(HTTPException)
    async def bounded_request_error(_request, error):
        return JSONResponse({'error': {'code': 'request_rejected', 'message': str(error.detail)}},
                            status_code=error.status_code)


    @app.get('/api/health')
    async def health():
        return {'status': 'ok', 'name': 'DeekSuck', 'public': os.getenv('DEEKSUCK_TRUST_CLOUDFLARE') == '1'}




    @app.post('/api/login')
    async def login(request: Request):
        gateway.allow_mutation(request)
        data = await body(request)
        username, password = data.get('username'), data.get('password')
        if not isinstance(username, str) or not isinstance(password, str) or not 1 <= len(username) <= 20 or not 1 <= len(password) <= 128:
            raise CoreError('请输入用户名和密码', 422, 'invalid_login')
        peer = request.client.host if request.client else 'unknown'
        if os.getenv('DEEKSUCK_TRUST_CLOUDFLARE') == '1' and peer in {'127.0.0.1', '::1'}:
            peer = request.headers.get('cf-connecting-ip') or peer
        # Fixed peer buckets keep random usernames from bypassing the limit or
        # growing an unbounded dictionary before authentication.
        now = time.monotonic()
        gateway.attempts = {p: times for p, times in gateway.attempts.items() if times and times[-1] > now - 300}
        if peer not in gateway.attempts and len(gateway.attempts) >= 4096:
            raise CoreError('尝试次数过多，请稍后重试', 429, 'login_rate_limited')
        bucket = gateway.attempts.setdefault(peer, [])
        bucket[:] = [t for t in bucket if t > time.monotonic() - 300]
        if len(bucket) >= 10:
            raise CoreError('尝试次数过多，请稍后重试', 429, 'login_rate_limited')
        bucket.append(time.monotonic())
        payload = await gateway.core.login(username, password)
        # Successful logins still count toward the bounded peer window.
        token, csrf = gateway.store.create_session(payload)
        response = JSONResponse({'authenticated': True, 'user': public_user(payload['user']), 'csrf_token': csrf})
        response.set_cookie(COOKIE, token, max_age=7 * 86400, httponly=True, samesite='strict',
                            secure=request.url.hostname == 'ai.iphone5.cn', path='/')
        return response

    @app.get('/api/session')
    async def session(request: Request):
        if not gateway.store.session(request.cookies.get(COOKIE)):
            return {'authenticated': False}
        sess, user = await gateway.member(request)
        return {'authenticated': True, 'user': public_user(user), 'csrf_token': sess['csrf']}

    @app.post('/api/logout')
    async def logout(request: Request):
        gateway.allow_mutation(request)
        # The origin and this browser's CSRF token have been checked. Close
        # its local grant before any upstream wait, even if /self is throttled.
        token = request.cookies.get(COOKIE)
        sess = gateway.store.session(token)
        if not sess:
            raise CoreError('请先登录', 401, 'unauthorized')
        gateway.store.delete_session(token)
        outcome = {'success': True}
        try:
            # The desktop's logout request has a ten-second transport budget.
            async with asyncio.timeout(7):
                user = await gateway.core.self(sess)
                if int(user['id']) != sess['user_id']:
                    raise CoreError('登录身份不匹配', 403, 'account_mismatch')
                await gateway.core.call('POST', '/api/user/auth/logout', sess)
        except (CoreError, httpx.HTTPError, TimeoutError) as error:
            outcome.update(upstream_logout_confirmed=False,
                           upstream_status=error.status if isinstance(error, CoreError) else 503)
        response = JSONResponse(outcome)
        response.delete_cookie(COOKIE, path='/', httponly=True, samesite='strict',
                               secure=request.url.hostname == 'ai.iphone5.cn')
        return response







    @app.get('/api/overview')
    async def overview(request: Request):
        sess, user = await gateway.member(request)
        logs = await usage_rows(sess)
        summary = summarize(logs)
        return {'credits': {'balance': credits(user.get('quota')), 'total_spent': credits(user.get('used_quota')),
                            'gift_balance': None}, 'usage': summary,
                'api_base_url': str(request.base_url).rstrip('/') + '/v1'}

    async def usage_rows(sess, start=None, end=None):
        from .usage import window
        if start is None or end is None:
            start, end, _zone = window()
        rows = []
        for page in range(1, 11):
            data = await gateway.core.call('GET', '/api/log/self', sess,
                params={'p': page, 'page_size': 100, 'start_timestamp': start, 'end_timestamp': end - 1})
            items = gateway.core.items(data)
            rows.extend(items)
            if len(items) < 100:
                break
        return rows

    def summarize(rows):
        from .usage import summary
        return summary(rows)

    @app.get('/api/usage')
    async def usage(request: Request, days: int = 30, key_id: int | None = None,
                    start_timestamp: int | None = None, end_timestamp: int | None = None,
                    timezone: int = 28800, group_by: str = 'model'):
        sess, _user = await gateway.member(request)
        from .usage import window, aggregate
        if group_by not in {'model', 'key', 'apiKey'}:
            raise CoreError('分组参数不正确', 422, 'invalid_group')
        start, end, zone = window(days, start_timestamp, end_timestamp, timezone)
        rows = await usage_rows(sess, start, end)
        return aggregate(rows, start, end, zone, key_id, len(rows) >= 1000)

    @app.get('/api/keys')
    async def keys(request: Request):
        sess, user = await gateway.member(request)
        own = gateway.store.key_metadata(user['id'])
        result = []
        for k in await gateway.core.keys(sess):
            meta = own.get(int(k['id']), {})
            if meta.get('internal'):
                continue
            result.append({'id': k['id'], 'name': k.get('name', ''), 'masked_key': meta.get('masked_key', '••••••••'),
                           'status': ('disabled' if meta.get('revoked_at') else {1: 'enabled', 2: 'disabled', 3: 'expired', 4: 'exhausted'}.get(int(k.get('status', 1)), 'disabled')),
                           'quota': None if k.get('unlimited_quota') else credits(k.get('remain_quota')), 'used_credits': credits(k.get('used_quota')),
                           'models': [x for x in k.get('model_limits', '').split(',') if x],
                           'created_at': meta.get('created_at'), 'expires_at': k.get('expired_time', -1),
                           'persona': None})
        return {'items': result}




    # Remaining handlers are registered separately to keep the account boundary
    # independent of model, media and administrator integration.
    from .recharge import register_recharge
    register_recharge(app, gateway)
    from .invitations import register_invitations
    register_invitations(app, gateway)








    # Outside the site's HTTP-only middleware so the same gate covers upgrades
    # and Pocket keeps its own origin check rather than the site JSON CSRF token.
    return app
