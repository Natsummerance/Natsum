"""Device-bound Pocket responses. Preserve the existing mount's HTTP policy.

One WebSocket belongs to exactly one authenticated account / installation
revision. There is no listening port or client-supplied network destination.
"""
import asyncio
import hmac
import json
import time

import httpx
from starlette.websockets import WebSocketDisconnect

from .core import CoreError

PROTOCOL = 'natsum-pocket-v1'
CHUNK = 64 * 1024
WINDOW = 12
HEADERS = frozenset(('content-type','content-length','content-encoding','cache-control',
                     'content-disposition','content-range','accept-ranges','location',
                     'x-natsum-version','etag','last-modified','vary',
                     'content-security-policy','x-natsum-run-owner','x-natsum-executor','x-natsum-task',
                     'x-natsum-permission','x-natsum-plan-active','x-natsum-mode-revision','x-natsum-native-mode'))


class Reply(httpx.AsyncByteStream):
    def __init__(self, channel, key, read_timeout=120):
        self.channel, self.key = channel, key
        self.read_timeout = read_timeout
        self.end = False
        self.frames = asyncio.Queue(WINDOW+3)
        self.available = asyncio.Semaphore(WINDOW)
        self.closed = False

    def fail(self):
        if self.closed:
            return
        self.closed = True
        for _ in range(WINDOW+1):
            self.available.release()
        while not self.frames.empty():
            self.frames.get_nowait()
        self.frames.put_nowait(httpx.ReadError('Pocket connection ended'))

    async def next(self, timeout):
        try:
            item = await asyncio.wait_for(self.frames.get(), timeout)
        except TimeoutError as exc:
            raise httpx.ReadTimeout('Pocket timeout') from exc
        if isinstance(item, Exception):
            raise item
        return item

    async def __aiter__(self):
        try:
            while True:
                data = await self.next(self.read_timeout)
                if data is None:
                    self.end = True
                    return
                if not isinstance(data,bytes):
                    raise httpx.ReadError('Invalid Pocket response')
                yield data
                if not self.end and not self.closed:
                    await self.channel.send({'op':'ack','id':self.key})
        finally:
            await self.aclose()

    async def aclose(self):
        self.channel.waiters.pop(self.key, None)
        if not self.closed and not self.end:
            try:
                await self.channel.send({'op':'cancel','id':self.key})
            except httpx.HTTPError:
                pass
        self.closed = True


class Connection(httpx.AsyncBaseTransport):
    def __init__(self, relay, row, ws):
        self.relay, self.row, self.ws = relay, row, ws
        self.module_cache = {}
        self.next_key = 0
        self.waiters = {}
        self.write = asyncio.Lock()
        self.finished = False

    async def send(self, packet):
        if self.finished:
            raise httpx.ConnectError('Pocket disconnected')
        try:
            async with asyncio.timeout(20), self.write:
                if isinstance(packet,bytes):
                    await self.ws.send_bytes(packet)
                else:
                    await self.ws.send_json(packet)
        except (RuntimeError,OSError,WebSocketDisconnect,TimeoutError) as exc:
            raise httpx.WriteError('Pocket disconnected') from exc

    async def handle_async_request(self, request):
        self.relay.check_binding(self.row)
        if (self.finished or self.relay.links.get(self.row['id']) is not self or
                not hmac.compare_digest(request.headers.get('x-natsum-remote-auth',''),
                                        self.relay.auth(self.row))):
            raise httpx.ConnectError('Pocket disconnected')
        if len(self.waiters)>=80:
            raise httpx.PoolTimeout('Pocket busy')
        self.next_key = self.next_key % 0xfffffff0 + 1
        key = self.next_key
        # Respect the short portal health probe without shortening the
        # chat event stream or retrying a submitted turn.
        limits = request.extensions.get('timeout') or {}
        reply = self.waiters[key] = Reply(self,key,limits.get('read',120))
        try:
            headers = {k:v for k,v in request.headers.items() if k not in (
                'host','cookie','origin','authorization','x-natsum-remote-auth','proxy-authorization')}
            await self.send({'op':'request','id':key,'method':request.method,
                             'path':request.url.raw_path.decode('ascii'),'headers':headers})
            async for chunk in request.stream:
                for begin in range(0,len(chunk),CHUNK):
                    try:
                        await asyncio.wait_for(reply.available.acquire(),limits.get('write',30))
                    except TimeoutError as exc:
                        raise httpx.WriteTimeout('Pocket upload timed out') from exc
                    if reply.closed:
                        raise httpx.WriteError('Pocket disconnected')
                    await self.send(key.to_bytes(4,'big')+chunk[begin:begin+CHUNK])
            await self.send({'op':'end','id':key})
            result = await reply.next(limits.get('read',90))
            if (not isinstance(result,dict) or result.get('op')!='headers' or
                    type(result.get('status')) is not int or not 200<=result['status']<=599):
                raise httpx.ReadError('Invalid Pocket headers')
            self.relay.check_binding(self.row)
            return httpx.Response(result['status'],stream=reply,headers={
                name:value for name,value in result['headers'].items() if name in HEADERS
                and isinstance(value,str) and value.isascii() and not any(c in value for c in '\n\r\0')
            })
        except BaseException:
            await reply.aclose()
            raise

    async def shutdown(self,code):
        if self.finished:
            return
        self.finished = True
        for reply in self.waiters.values():
            reply.fail()
        self.waiters.clear()
        try:
            await self.ws.close(code=code)
        except (RuntimeError,WebSocketDisconnect,OSError):
            pass

    async def serve(self):
        tick = time.monotonic()
        while not self.finished:
            event = await asyncio.wait_for(self.ws.receive(),45)
            if event['type']=='websocket.disconnect':
                break
            if time.monotonic()-tick > 10:
                self.relay.check_binding(self.row)
                await self.relay.active_account(self.row)
                tick=time.monotonic()
            frame = event.get('bytes')
            if frame is not None:
                if not 4<len(frame)<=CHUNK+4:
                    raise ValueError()
                key, value = int.from_bytes(frame[:4],'big'), frame[4:]
                op = 'body'
            else:
                text = event.get('text','')
                if not text or len(text)>32768:
                    raise ValueError()
                value = json.loads(text)
                if not isinstance(value,dict):
                    raise ValueError()
                op = value.get('op')
                if op=='ping':
                    await self.send({'op':'pong'})
                    continue
                key = value.get('id')
            if type(key) is not int:
                raise ValueError()
            reply = self.waiters.get(key)
            if reply is None or reply.closed:
                continue
            if op=='ack':
                reply.available.release()
            elif op=='error' or reply.frames.full():
                reply.fail()
            elif op in ('headers','end','body'):
                reply.frames.put_nowait(None if op=='end' else value)
            else:
                raise ValueError()


class Offline(httpx.AsyncBaseTransport):
    async def handle_async_request(self, request):
        raise httpx.ConnectError('Pocket offline')


async def serve_device(relay, ws, device_id):
    link = None
    code = 1008
    try:
        if ws.headers.get('origin') or ws.scope.get('query_string'):
            return
        row=relay.row(device_id)
        if not row or not row['enabled']:
            # Reject with an explicit terminal close. HTTP 403 during upgrade
            # cannot be distinguished from a transient proxy by a WS client.
            await ws.accept()
            return
        attempts=[t for t in relay.attempts.get(device_id,[]) if t>time.monotonic()-60]
        if len(attempts)>=24:
            code=1013
            return
        relay.attempts[device_id]=[*attempts,time.monotonic()]
        await ws.accept()
        hello=await asyncio.wait_for(ws.receive_text(),8)
        if not isinstance(hello,str) or len(hello)>150 or not hello.isascii():
            return
        if not relay.uses_link(row) or not hmac.compare_digest(hello,relay.auth(row)):
            return
        await relay.active_account(row)
        async with relay.lock:
            relay.check_binding(row)
            prior=relay.links.pop(device_id,None)
            if prior:
                await prior.shutdown(1008)
            link=Connection(relay,row,ws)
            relay.links[device_id]=link
        await link.send({'op':'ready'})
        code=1012
        await link.serve()
    except CoreError:
        code=1008
    except (RuntimeError,KeyError,OSError,ValueError,TypeError,httpx.HTTPError,TimeoutError,WebSocketDisconnect):
        pass
    finally:
        if link:
            if relay.links.get(device_id) is link:
                del relay.links[device_id]
            await link.shutdown(code)
        else:
            try:
                await ws.close(code=code)
            except (RuntimeError,OSError,WebSocketDisconnect):
                pass
