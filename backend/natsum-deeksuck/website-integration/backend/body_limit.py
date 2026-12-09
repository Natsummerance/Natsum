"""Bound request bodies before multipart parsing can spool them to disk."""
import asyncio
import re
from starlette.responses import JSONResponse


class BodyLimit:
    def __init__(self, app, json_limit=16*1024*1024, upload_limit=21*1024*1024):
        self.app, self.json_limit, self.upload_limit = app, json_limit, upload_limit

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope['method'] not in {'POST', 'PUT', 'PATCH'}:
            return await self.app(scope, receive, send)
        headers = dict(scope.get('headers', []))
        maximum = self.upload_limit if b'multipart/form-data' in headers.get(b'content-type', b'') else self.json_limit
        if scope.get('path') == '/api/harness/auxiliary/v1/chat/completions':
            maximum = 32 * 1024 * 1024
        elif scope.get('path') == '/api/harness/auxiliary/title':
            maximum = 64 * 1024
        elif re.fullmatch(r'/api/harness/shares/preparations/[a-fA-F0-9-]{36}/artifacts',scope.get('path','')):
            maximum = 50 * 1024 * 1024 + 256 * 1024
        size, chunks = 0, []
        # Validate the complete bounded envelope BEFORE Starlette creates a
        # SpooledTemporaryFile. A chunked oversized body never reaches parsing.
        while True:
            try:
                message = await asyncio.wait_for(receive(), 30)
            except asyncio.TimeoutError:
                return await JSONResponse({'error': {'code': 'upload_timeout', 'message': '上传超时，请重试'}},
                                          status_code=408)(scope, receive, send)
            if message['type'] == 'http.disconnect':
                return
            if message['type'] != 'http.request':
                continue
            size += len(message.get('body', b''))
            if size > maximum:
                return await JSONResponse({'error': {'code': 'request_too_large', 'message': '请求超过平台大小限制'}},
                                          status_code=413)(scope, receive, send)
            chunks.append(message.get('body', b''))
            if not message.get('more_body', False):
                break
        delivered = False

        async def bounded_receive():
            nonlocal delivered
            if not delivered:
                delivered = True
                payload = b''.join(chunks)
                chunks.clear()
                return {'type': 'http.request', 'body': payload, 'more_body': False}
            return await receive()

        return await self.app(scope, bounded_receive, send)
