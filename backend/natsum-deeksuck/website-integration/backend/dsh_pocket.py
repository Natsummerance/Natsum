"""ID-1-only gateway to the Mac's already-running DSH Pocket."""
import asyncio
import hashlib
import logging
import re
import socket
from http.cookies import SimpleCookie
from urllib.parse import parse_qsl, unquote, quote, urljoin, urlsplit

import anyio
import httpx
from starlette.middleware.gzip import GZipMiddleware
from starlette.requests import ClientDisconnect, Request
from starlette.responses import JSONResponse, RedirectResponse, Response, StreamingResponse
from starlette.websockets import WebSocket, WebSocketDisconnect
from websockets.asyncio.client import connect
from websockets.exceptions import WebSocketException

from .core import CoreError
from .pocket_ui import page, private_asset, unavailable_page, workspace_response

HOST = 'ai.iphone5.cn'
ORIGIN = 'https://' + HOST
MOUNT = '/dsh'
UPSTREAM = 'http://127.0.0.1:7317'
SITE_COOKIE = 'deeksuck_session'
POCKET_COOKIE = re.compile(r'(?:dsh-pocket-session|dsh-auth-[A-Za-z0-9_-]{43})\Z')
COOKIE_VALUE = re.compile(r'[A-Za-z0-9_.~=-]{1,4096}\Z')
MUX = '/api/remote.mux'
EVENT_RESULT = '/api/$events/result'
PLUGIN_EVENTS = '/plugins/events'
EVENT_HEARTBEAT = 20
EVENT_HEADERS_TIMEOUT = 15
NATSUM_HEADERS_TIMEOUT = 75
LOG = logging.getLogger(__name__)
DOCUMENTS = {'/', '/index.html', '/pair'}
STATIC = {'/manifest.webmanifest', '/apple-touch-icon.png', '/favicon-dark.svg', '/favicon.svg',
          '/icon-192.png', '/icon-512.png', '/icon-maskable-512.png', '/sw.js', '/pocket-status',
          '/open-in-app/apps'}
READ = {'GET', 'HEAD'}
RPC_METHODS = READ | {'POST', 'PUT', 'PATCH', 'DELETE'}
REQUEST_HEADERS = {'accept', 'content-type', 'user-agent', 'range', 'if-range'}
RESPONSE_HEADERS = {'content-type', 'content-encoding', 'content-length', 'content-disposition',
                    'content-range', 'accept-ranges'}
HEADERS = {'cache-control': 'private, no-store, no-transform', 'referrer-policy': 'no-referrer',
           'x-content-type-options': 'nosniff', 'strict-transport-security': 'max-age=31536000',
           'x-frame-options': 'DENY', 'x-robots-tag': 'noindex, nofollow'}
SANDBOX = "sandbox; default-src 'none'; frame-ancestors 'none'"
FILE_POLICY = "sandbox; default-src 'none'; frame-ancestors 'self'"
BUILD_ASSET = re.compile(r'/assets/(?:[^/]+/)*[^/]+-[A-Za-z0-9_-]{8,}\.(?:js|css)\Z')
SCRIPT_TYPES = {'text/javascript', 'application/javascript', 'text/css'}
CACHE_POLICY = 'private, no-cache, must-revalidate, no-transform'


def public_content_route(path,method):
    if method!='GET' or not isinstance(path,str):return False
    match=re.fullmatch(r'/natsum-files/v1/natsum/content/[A-Za-z0-9_-]{8,128}/(.{1,8192})',path)
    if not match:return False
    try:decoded=unquote(match[1],errors='strict')
    except UnicodeError:return False
    return ('\\' not in decoded and not any(ord(c)<32 or ord(c)==127 for c in decoded)
            and all(part not in ('','.','..') for part in decoded.split('/')))


def versioned_code_tag(path, query, headers):
    if headers.get('content-type', '').split(';', 1)[0].lower() not in SCRIPT_TYPES:
        return None
    asset = not query and BUILD_ASSET.fullmatch(path)
    bundle = (path.startswith('/plugins/') and 'immutable' in headers.get('cache-control', '').lower()
              and any(key == 'rev' and re.fullmatch(r'[A-Za-z0-9_-]{6,128}', value)
                      for key, value in parse_qsl(query)))
    if asset or bundle:
        key = hashlib.sha256(f'{path}?{query}'.encode('ascii')).hexdigest()
        return f'W/"{key}"'
    return None


def code_cache(request, tag, source='versioned-component'):
    headers = {'ETag': tag, 'Cache-Control': CACHE_POLICY, 'Vary': 'Accept-Encoding',
               'X-Pocket-Cache': source}
    seen = (value.strip().removeprefix('W/') for value in request.headers.get('if-none-match', '').split(','))
    return headers, tag.removeprefix('W/') in seen


def target_path(scope, mount=MOUNT):
    raw = scope.get('raw_path', b'')
    # A published bundle may have Unicode resource names. Canonicalize only
    # this bounded public lease route, without relaxing general route parsing.
    if raw.startswith((mount+'/natsum-files/v1/natsum/content/').encode('ascii')):
        try:content=raw[len(mount):].decode('ascii')
        except UnicodeError:return None
        if not public_content_route(content,scope.get('method')):return None
        head,relative=content.split('/content/',1)
        lease,tail=relative.split('/',1)
        return head+'/content/'+lease+'/'+quote(unquote(tail,errors='strict'),safe='/-._~')
    # Native foreground interactions return their answer on this literal RPC path.
    if raw == (mount + EVENT_RESULT).encode('ascii'):
        return EVENT_RESULT
    # The actual browser routes need only unambiguous ASCII URL segments.
    # Local file paths travel in the query, never in this route selector.
    if not re.fullmatch(re.escape(mount.encode('ascii')) + rb'(?:/[A-Za-z0-9._~@+/-]*)?', raw):
        return None
    path = raw[len(mount):].decode('ascii')
    if '//' in path or any(part in {'.', '..'} for part in path.split('/')):
        return None
    return path


def allowed_route(path, method):
    if path == EVENT_RESULT:
        return method == 'POST'
    if path in DOCUMENTS | STATIC | {''} or path.startswith(('/assets/', '/plugins/')):
        return method in READ or (path == '/pair' and method == 'POST')
    # Remote inspector, connection bootstrap, OAuth and Pocket administration
    # aren't part of this public surface. Pairing itself stays gated by ID 1.
    if re.match(r'^/api/(?:experimental-inspector|liveshare)(?:[./]|$)', path, re.I):
        return False
    return (path == '/api' or path.startswith('/api/')) and path != MUX and method in RPC_METHODS


def pocket_cookies(request):
    return '; '.join(name + '=' + value for name, value in request.cookies.items()
                     if POCKET_COOKIE.fullmatch(name) and COOKIE_VALUE.fullmatch(value))


def mounted_cookie(value, mount=MOUNT, allowed=POCKET_COOKIE):
    jar = SimpleCookie()
    jar.load(value)
    if len(jar) != 1:
        return None
    name, cookie = next(iter(jar.items()))
    if not allowed.fullmatch(name) or (cookie.value and not COOKIE_VALUE.fullmatch(cookie.value)):
        return None
    cookie['domain'] = ''
    cookie['path'] = mount + '/'
    cookie['secure'] = True
    cookie['httponly'] = True
    cookie['samesite'] = 'Strict'
    return cookie.OutputString()


def mounted_location(path, remote, location, mount=MOUNT):
    original = urlsplit(location)
    if (original.netloc or original.scheme) and f'{original.scheme}://{original.netloc}' != remote:
        raise ValueError('external Pocket redirect')
    resolved = urlsplit(urljoin(remote + path, location))
    target = unquote(resolved.path)
    if (not re.fullmatch(r'/[A-Za-z0-9._~@+/-]*', target) or '//' in target
            or any(p in {'.', '..'} for p in target.split('/')) or not allowed_route(target, 'GET')):
        raise ValueError('unrecognized Pocket redirect')
    # Never expose a desktop launch credential. Only file version redirects need
    # query parameters; the pairing and shell redirects only need their paths.
    query = resolved.query if target == '/api/file' else ''
    if any(key.lower() == 'token' for key, _ in parse_qsl(query)):
        raise ValueError('credential in Pocket redirect')
    return mount + target + ('?' + query if query else '')


async def pocket_user(gateway,session):
    # A single navigation issues dozens of module requests and concurrent RPCs.
    # Collapse duplicate account lookups only within the same site session. The
    # local session and device registry are still checked for every request.
    sid=session.get('sid')
    if not sid:return await gateway.core.self(session)
    loop=asyncio.get_running_loop()
    cache=vars(gateway).setdefault('_pocket_checks',{})
    item=cache.get(sid)
    if not item or item[0]<=loop.time():
        task=asyncio.create_task(gateway.core.self(session))
        item=(loop.time()+2,task)
        cache[sid]=item
        def discard():
            if cache.get(sid) is item:cache.pop(sid,None)
        loop.call_later(2,discard)
        def completed(future):
            if future.cancelled() or future.exception() is not None:discard()
        task.add_done_callback(completed)
    user=await asyncio.shield(item[1])
    current=gateway.store.session_by_hash(sid)
    if not current or int(current['user_id'])!=int(user['id']):
        raise CoreError('请重新登录',401,'unauthorized')
    return user


class PocketMount:
    def __init__(self, app, gateway, *, upstream=UPSTREAM, transport=None, recheck=10,
                 mount=MOUNT, product='DSH', native_origin=None, member_access=False):
        self.app, self.gateway = app, gateway
        self.upstream, self.transport, self.recheck = upstream, transport, recheck
        if (not re.fullmatch(r'/(?:dsh|natsum(?:/devices/[a-f0-9]{32})?)',mount)
                or product not in {'DSH', 'Natsum'}):
            raise ValueError('unsupported Pocket mount')
        self.mount, self.product = mount, product
        self.native_origin = native_origin or upstream
        self.member_access = member_access
        self.compressed = GZipMiddleware(self.serve_http, minimum_size=1024, compresslevel=5)

    def local_upstream(self):
        # If the Mac loses this LAN address, don't forward Pocket cookies to
        # another device that acquires it. No packet is sent by this bind.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind((urlsplit(self.upstream).hostname, 0))

    async def remember_document(self, payload):
        pass

    async def matched_asset(self, request, path):
        return None

    async def recheck_native(self,request,elapsed):
        await self.authorize(request)

    async def authorize_public_content(self,request):
        # The native owner validates the original random active lease. Only
        # already-published public bundles use this cookie-free sandbox path.
        if self.product!='Natsum':raise CoreError('资源不存在',404,'not_found')

    async def authorize(self, request):
        token = request.cookies.get(SITE_COOKIE)
        if not token or not re.fullmatch(r'[\w-]{43}', token, re.ASCII):
            raise CoreError('请先登录', 401, 'unauthorized')
        session = self.gateway.store.session(token)
        if not session:
            raise CoreError('请先登录', 401, 'unauthorized')
        if session['user_id'] != 1:
            raise CoreError('仅站点管理员 ID 1 可以访问', 403, 'forbidden')
        user = await pocket_user(self.gateway,session) if self.product=='Natsum' else await self.gateway.core.self(session)
        if int(user['id']) != 1 or int(user.get('role', 0)) < 10 or not self.gateway.store.session(token):
            raise CoreError('仅站点管理员 ID 1 可以访问', 403, 'forbidden')

    async def __call__(self, scope, receive, send):
        path = scope.get('path', '')
        if scope['type'] not in {'http', 'websocket'} or not (path == self.mount or path.startswith(self.mount + '/')):
            return await self.app(scope, receive, send)
        target = target_path(scope, self.mount)
        if scope['type'] == 'websocket':
            return await self.websocket(WebSocket(scope, receive, send), target)
        headers = dict(scope.get('headers', []))
        if (scope['method'] == 'GET' and target and target != PLUGIN_EVENTS
                and (target in DOCUMENTS or target.startswith(('/assets/', '/plugins/')))
                and b'range' not in headers):
            return await self.compressed(scope, receive, send)
        return await self.serve_http(scope, receive, send)

    async def serve_http(self, scope, receive, send):
        target = target_path(scope, self.mount)
        request = Request(scope, receive)
        navigation = (target in DOCUMENTS | {''} and request.method == 'GET'
                      and 'text/html' in request.headers.get('accept', ''))
        try:
            if navigation:
                async with asyncio.timeout(9):
                    response = await self.http(request, target)
            else:
                response = await self.http(request, target)
        except CoreError as error:
            if error.status in {401, 403} and navigation:
                response = page('login', status=error.status, mount=self.mount, product=self.product,
                                member=self.member_access)
            else:
                response = JSONResponse({'error': {'code': error.code, 'message': error.message}}, error.status)
        except ClientDisconnect:
            return
        except (httpx.HTTPError, OSError, ValueError, TimeoutError):
            response = (unavailable_page(mount=self.mount, product=self.product) if navigation else
                        JSONResponse({'error': {'code': 'dsh_unavailable',
                            'message': f'暂时无法连接 Mac 上的 {self.product}。'}}, 502))
        cache_control = response.headers.get('cache-control', HEADERS['cache-control'])
        response.headers.update(HEADERS)
        response.headers['cache-control'] = cache_control
        if target == '/api/file' and response.status_code in {200, 206}:
            response.headers['x-frame-options'] = 'SAMEORIGIN'
            response.headers['content-security-policy'] = FILE_POLICY
        elif self.product=='Natsum' and public_content_route(target,request.method) and response.status_code==200:
            # This is an original opaque sandbox containing already-public
            # assets. DENY/script-src none would prevent its actual renderer;
            # retain the native sandbox CSP and same-origin embedding scope.
            response.headers['x-frame-options']='SAMEORIGIN'
            response.headers.setdefault('content-security-policy',SANDBOX)
        elif (self.product=='Natsum' and target and target.startswith(('/assets/','/pdfjs/'))
              and target.endswith(('.js','.mjs')) and response.status_code==200
              and 'javascript' in response.headers.get('content-type','')):
            # A dedicated worker inherits its own response policy. The diff
            # renderer instantiates the bundled highlighting WASM inside it.
            response.headers['content-security-policy']=(
                "default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self'; "
                "worker-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'")
        elif 'content-security-policy' not in response.headers:
            response.headers['content-security-policy'] = SANDBOX
        await response(scope, receive, send)

    async def http(self, request, path):
        if request.headers.get('host') != HOST:
            return Response(status_code=403)
        if request.headers.get('x-forwarded-proto') == 'http':
            return RedirectResponse(ORIGIN + self.mount + '/', 307)
        if self.product=='Natsum' and public_content_route(path,request.method):
            await self.authorize_public_content(request)
        else:
            await self.authorize(request)
        if path is None or not (allowed_route(path, request.method)
                                or self.product == 'Natsum' and path.startswith('/natsum-files/')
                                and request.method in RPC_METHODS
                                or self.product == 'Natsum' and request.method in READ
                                and (path.startswith(('/material-icons/','/pdfjs/')) or path=='/favicon.ico')):
            return Response(status_code=404)
        if path == '':
            return RedirectResponse(self.mount + '/', 307)
        if request.method not in READ and (request.headers.get('origin') != ORIGIN
                                           or request.headers.get('sec-fetch-site') == 'cross-site'):
            return Response(status_code=403)
        query = request.scope.get('query_string', b'').decode('ascii')
        if len(query) > 8192 or any(key.lower() == 'token' for key, _ in parse_qsl(query)):
            return Response(status_code=404)
        asset = private_asset(path, mount=self.mount)
        if asset is not None:
            return asset
        bundle_revision = (path.startswith('/assets/dumps/plugins/@dumps/dumps-client-ui-react/')
                           and re.fullmatch(r'rev=[0-9a-f]{64}',query))
        if (self.product == 'Natsum' and request.method == 'GET' and 'range' not in request.headers
                and (bundle_revision or (not query and (BUILD_ASSET.fullmatch(path) or path.startswith('/assets/dumps/'))))):
            response = await self.matched_asset(request, path)
            if response is not None:
                return response
        if path == '/open-in-app/apps':
            # Pocket previews files in the browser. Desktop application launchers
            # are deliberately unavailable in a remote session.
            return JSONResponse({'apps': []})
        if path == '/pair' and request.method in READ:
            return page('pair', mount=self.mount, product=self.product)
        if path == '/pocket-status':
            self.local_upstream()
            async with httpx.AsyncClient(transport=self.transport, trust_env=False, timeout=3) as health:
                result = await health.get(self.upstream + '/healthz')
                ready = result.is_success and result.json().get('ok') is True
            return JSONResponse({'desktop': 'reachable' if ready else 'unreachable'})
        self.local_upstream()
        native_fetch = (self.product == 'Natsum' and request.method == 'POST'
                        and path in ('/natsum-files/v1/natsum/nativeFetch','/natsum-files/v1/natsum/feedbackUpload','/natsum-files/v1/natsum/shareUpload'))
        headers = {k: v for k, v in request.headers.items() if k in REQUEST_HEADERS}
        if self.product == 'Natsum' and request.headers.get('x-natsum-intent') == '1':
            headers['x-natsum-intent'] = '1'
        if self.product == 'Natsum' and request.headers.get('x-natsum-workspace'):
            headers['x-natsum-workspace'] = request.headers['x-natsum-workspace']
        if native_fetch:
            for name in ('x-natsum-executor', 'x-natsum-native-session',
                         'x-natsum-native-route', 'x-natsum-native-method',
                         'x-natsum-feedback-upload','x-natsum-feedback-part','x-natsum-share-preparation'):
                if name in request.headers:
                    headers[name] = request.headers[name]
            if 'content-length' in request.headers:
                declared = request.headers['content-length']
                if not declared.isascii() or not declared.isdigit():
                    return Response(status_code=400)
                headers['content-length'] = declared
        headers.update(cookie=pocket_cookies(request), origin=self.native_origin,
                       host=urlsplit(self.native_origin).netloc, **{'accept-encoding': 'identity'})
        # Ask the desktop to compress static modules *before* the device
        # tunnel. Older desktops can still send identity for the gateway to gzip.
        if (self.product == 'Natsum' and request.method == 'GET' and 'range' not in headers
                and path.startswith('/assets/') and path.endswith(('.js','.mjs','.css','.wasm'))
                and 'gzip' in {part.strip().lower() for part in request.headers.get('accept-encoding','').split(',')}):
            headers['accept-encoding'] = 'gzip'
        headers.update(self.native_headers(request))
        if path in DOCUMENTS and request.method in READ:
            headers['accept'] = 'text/html'
        payload = None
        if native_fetch:
            # The original native route owns its upload limit. Preserve its
            # streaming body and progress response through the website mount.
            payload = request.stream()
        elif request.method not in READ:
            maximum = 4096 if path == '/pair' else 16 * 1024 * 1024
            if self.product == 'Natsum':
                # Keep image-bearing turns and queued edits at the desktop's
                # JSON limit. Binary transfers use the streaming path above.
                if path in ('/natsum-files/v1/natsum/chat', '/natsum-files/v1/natsum/gloom',
                            '/natsum-files/v1/natsum/runs', '/natsum-files/v1/natsum/modelText'):
                    maximum = 64 * 1024 * 1024
                elif path == '/natsum-files/v1/natsum/platform':
                    maximum = 32 * 1024 * 1024
            payload = bytearray()
            async with asyncio.timeout(30):
                async for chunk in request.stream():
                    if len(payload) + len(chunk) > maximum:
                        return Response(status_code=413)
                    payload.extend(chunk)
        events = (request.method == 'GET' and path == PLUGIN_EVENTS
                  or self.product == 'Natsum' and path in ('/natsum-files/v1/natsum/chat','/natsum-files/v1/natsum/runs'))
        client = httpx.AsyncClient(transport=self.transport, trust_env=False, follow_redirects=False,
                                   timeout=httpx.Timeout(90, connect=3,
                                       read=None if events or native_fetch else 90,
                                       write=None if native_fetch else 90))
        try:
            outgoing = httpx.Request(request.method, self.upstream + path + ('?' + query if query else ''),
                                    headers=headers, content=payload if native_fetch else bytes(payload) if payload is not None else None)
            began = asyncio.get_running_loop().time()
            if events:
                # 冷启动时桌面准入和网络隧道都可能在首帧前等待。手机从快照核对回合，不能自动重发提交。
                native_run = self.product == 'Natsum' and path != PLUGIN_EVENTS
                try:
                    async with asyncio.timeout(NATSUM_HEADERS_TIMEOUT if native_run else EVENT_HEADERS_TIMEOUT):
                        result = await client.send(outgoing, stream=True)
                except TimeoutError:
                    if not native_run:
                        raise
                    await client.aclose()
                    return JSONResponse({'error': {'code': 'natsum_admission_timeout',
                        'message': '等待电脑确认超时，请先刷新会话查看原任务进度。'}}, 504)
            else:
                result = await client.send(outgoing, stream=True)
            private_reply = (self.product == 'Natsum' and path.startswith('/natsum-files/')
                             and not public_content_route(path, request.method))
            buffered = None
            content_type = result.headers.get('content-type', '').split(';', 1)[0].strip().lower()
            length = result.headers.get('content-length', '')
            if (private_reply and request.method != 'HEAD' and content_type == 'application/json'
                    and 'content-range' not in result.headers and 'location' not in result.headers
                    and result.headers.get('content-encoding', 'identity') == 'identity'
                    and re.fullmatch('[0-9]{1,6}',length) and 0 < int(length) <= 262144):
                # Deliver bounded command receipts together with their headers.
                # A delayed last chunk may arrive after logout or a new binding.
                buffered = bytearray()
                async with asyncio.timeout(30):
                    async for chunk in result.aiter_raw():
                        if len(buffered)+len(chunk)>int(length):
                            raise ValueError('Unexpected desktop response size')
                        buffered.extend(chunk)
                if len(buffered)!=int(length):
                    raise ValueError('Incomplete desktop response')
            if private_reply:
                await self.recheck_native(request,asyncio.get_running_loop().time()-began)
            kept = {k: v for k, v in result.headers.items() if k in RESPONSE_HEADERS}
            if self.product=='Natsum' and events:
                # 手机首帧和桌面使用同一份运行回执。只放行公开状态，设备凭证留在网关。
                for key in ('x-natsum-run-owner', 'x-natsum-executor', 'x-natsum-task',
                            'x-natsum-permission', 'x-natsum-plan-active',
                            'x-natsum-mode-revision', 'x-natsum-native-mode'):
                    if key in result.headers:kept[key]=result.headers[key]
                kept['x-accel-buffering']='no'
            if self.product=='Natsum' and public_content_route(path,request.method):
                if policy:=result.headers.get('content-security-policy'):
                    kept['content-security-policy']=policy
            if result.status_code == 200 and request.method in READ and 'range' not in request.headers:
                tag = versioned_code_tag(path, query, result.headers)
                if tag:
                    cache, unchanged = code_cache(request, tag)
                    if unchanged:
                        await client.aclose()
                        return Response(status_code=304, headers=cache)
                    kept.update(cache)
            if 'location' in result.headers:
                kept['location'] = mounted_location(path, self.upstream, result.headers['location'], self.mount)
            if result.status_code == 200 and path in {'/', '/index.html'} and request.method == 'GET':
                payload = await result.aread()
                await client.aclose()
                if self.product=='Natsum':
                    await self.remember_document(payload)
                    # Older desktop builds serve root-relative Vite entry tags. Keep
                    # them under the authenticated mount, including modulepreload.
                    payload=re.sub(rb"""(<(?:script|link)\b[^>]*?\b(?:src|href)=["'])/(assets/)""",
                                   rb"\1./\2",payload,flags=re.I)
                response = workspace_response(payload, mount=self.mount, product=self.product)
            elif request.method == 'HEAD' or result.status_code in {204, 304} or 'location' in kept:
                await client.aclose()
                if request.method != 'HEAD':
                    kept.pop('content-length', None)
                    kept.pop('content-encoding', None)
                response = Response(status_code=result.status_code, headers=kept)
            elif buffered is not None:
                await client.aclose()
                response = Response(bytes(buffered), status_code=result.status_code, headers=kept)
            elif (events and result.status_code == 200
                  and result.headers.get('content-type', '').lower().startswith('text/event-stream')
                  and result.headers.get('content-encoding', 'identity').lower() == 'identity'):
                kept.pop('content-length', None)
                kept['x-accel-buffering'] = 'no'
                response = StreamingResponse(self.plugin_events(request, client, result), headers=kept)
            elif private_reply:
                # A history response can also arrive in several chunks. Check
                # the grant until the last byte, including quiet periods. Keep
                # binary/range metadata and never insert SSE heartbeats here.
                if content_type == 'application/json' and 'content-range' not in kept:
                    kept.pop('content-length', None)
                kept['x-accel-buffering'] = 'no'
                response = StreamingResponse(self.plugin_events(request, client, result, keepalive=False),
                                             status_code=result.status_code, headers=kept)
            else:
                async def stream():
                    try:
                        async for chunk in result.aiter_raw():
                            yield chunk
                    finally:
                        with anyio.CancelScope(shield=True):
                            await client.aclose()
                response = StreamingResponse(stream(), status_code=result.status_code, headers=kept)
            # The upstream cannot overwrite the site's login cookie or set a
            # root-scoped DSH cookie.
            for value in result.headers.get_list('set-cookie'):
                cookie = self.mount_cookie(value)
                if cookie:
                    response.headers.append('set-cookie', cookie)
            return response
        except BaseException:
            await client.aclose()
            raise

    async def plugin_events(self, request, client, result, *, keepalive=True):
        chunks = result.aiter_raw()
        loop = asyncio.get_running_loop()
        next_check = loop.time() + EVENT_HEARTBEAT
        tail = b''
        pending = asyncio.create_task(anext(chunks))
        try:
            while True:
                done, _ = await asyncio.wait({pending}, timeout=max(0, next_check - loop.time()))
                if loop.time() >= next_check:
                    await asyncio.wait_for(self.authorize(request), timeout=5)
                    next_check = loop.time() + EVENT_HEARTBEAT
                if done:
                    chunk = pending.result()
                    if keepalive:
                        tail = (tail + chunk[-4:])[-4:]
                    yield chunk
                    pending = asyncio.create_task(anext(chunks))
                elif keepalive and (tail.endswith(b'\n\n') or tail.endswith(b'\r\n\r\n')):
                    # Comments keep the carrier alive without creating graph
                    # events. Only insert them after a complete SSE frame.
                    yield b': pocket keepalive\n\n'
        except (CoreError, StopAsyncIteration):
            return
        except (httpx.HTTPError, OSError) as exc:
            LOG.info('DSH Pocket plugin event stream closed (%s)', type(exc).__name__)
        finally:
            pending.cancel()
            with anyio.CancelScope(shield=True):
                await asyncio.gather(pending, return_exceptions=True)
                await result.aclose()
                await client.aclose()

    def native_headers(self, request):
        return {}

    def mount_cookie(self,value):
        return mounted_cookie(value,self.mount)

    async def websocket(self, ws, path):
        accepted = False
        close_code = 1000
        try:
            if (path != MUX or ws.scope.get('query_string') or ws.headers.get('host') != HOST
                    or ws.headers.get('origin') != ORIGIN or ws.headers.get('sec-fetch-site') == 'cross-site'
                    or ws.headers.get('x-forwarded-proto') == 'http'):
                return
            await self.authorize(ws)
            self.local_upstream()
            async with connect('ws' + self.upstream[4:] + MUX, origin=self.upstream,
                               additional_headers={'Cookie': pocket_cookies(ws)}, proxy=None,
                               subprotocols=ws.scope.get('subprotocols') or None,
                               open_timeout=5, close_timeout=2, max_size=16 * 1024 * 1024) as remote:
                await ws.accept(subprotocol=remote.subprotocol)
                accepted = True
                self.gateway.active_pocket_connections = getattr(self.gateway, 'active_pocket_connections', 0) + 1

                async def uplink():
                    while True:
                        frame = await ws.receive()
                        if frame['type'] == 'websocket.disconnect':
                            return
                        await remote.send(frame['bytes'] if frame.get('bytes') is not None else frame['text'])

                async def downlink():
                    async for frame in remote:
                        await (ws.send_bytes(frame) if isinstance(frame, bytes) else ws.send_text(frame))

                async def reauthorize():
                    while True:
                        await asyncio.sleep(self.recheck)
                        await asyncio.wait_for(self.authorize(ws), timeout=5)

                tasks = [asyncio.create_task(f()) for f in (uplink, downlink, reauthorize)]
                try:
                    done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    for task in done:
                        task.result()
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
        except (CoreError, httpx.HTTPError, WebSocketException, WebSocketDisconnect, OSError, ValueError):
            close_code = 1008 if accepted else 1000
        finally:
            if accepted:
                self.gateway.active_pocket_connections -= 1
            try:
                await ws.close(code=close_code)
            except (WebSocketDisconnect, RuntimeError, OSError):
                pass
