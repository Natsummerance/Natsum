"""Stream original native Fetch routes without a base64/JSON upload buffer."""
import http.client
from urllib.parse import unquote, urlsplit
from omlx import ModelError

_HOP = {'connection','keep-alive','proxy-authenticate','proxy-authorization',
        'te','trailer','transfer-encoding','upgrade','host','authorization','cookie',
        'origin','referer','content-length'}


def _chunks(handler, length):
    if length is not None:
        remaining=length
        while remaining:
            part=handler.rfile.read(min(65536,remaining))
            if not part:raise ModelError(400,'incomplete_native_body','文件传输未完成')
            remaining-=len(part)
            yield part
        return
    # HTTP/1.1 chunked bodies are decoded by the carrier; the original native
    # route receives bytes and enforces its own declared upload limit.
    while True:
        line=handler.rfile.readline(8193)
        try:
            if len(line)>8192 or not line.endswith(b'\r\n'):raise ValueError()
            count=int(line.split(b';',1)[0].strip(),16)
            if count<0:raise ValueError()
        except ValueError as error:
            raise ModelError(400,'invalid_native_body','文件传输分块无效') from error
        if count==0:
            for _ in range(128):
                trailer=handler.rfile.readline(8193)
                if trailer==b'\r\n':return
                if not trailer or len(trailer)>8192:break
            raise ModelError(400,'invalid_native_body','文件传输结束标记无效')
        while count:
            part=handler.rfile.read(min(65536,count))
            if not part:raise ModelError(400,'incomplete_native_body','文件传输未完成')
            count-=len(part)
            yield part
        if handler.rfile.read(2)!=b'\r\n':
            raise ModelError(400,'invalid_native_body','文件传输分块无效')


def relay(handler, bridge):
    if handler._header('X-Natsum-Intent')!='1' or handler._header('Sec-Fetch-Site') not in (None,'same-origin'):
        raise ModelError(403,'intent_required','请在工作台内进行文件操作')
    session=handler._header('X-Natsum-Native-Session')
    route=handler._header('X-Natsum-Native-Route')
    method=handler._header('X-Natsum-Native-Method') or 'POST'
    executor=handler._header('X-Natsum-Executor')
    if (not session or len(session)>4096 or not route or len(route)>32768
            or executor!='dsh' or method not in ('GET','HEAD','POST')):
        raise ModelError(400,'invalid_native_fetch','原生文件请求无效')
    try:
        session,route=unquote(session,errors='strict'),unquote(route,errors='strict')
        parsed=urlsplit('/'+route.removeprefix('/'))
    except (UnicodeError,ValueError) as error:
        raise ModelError(400,'invalid_native_fetch','原生文件地址无效') from error
    if (not parsed.path.startswith('/api/') or parsed.fragment or route.startswith('//')
            or '\\' in route or any(ord(char)<32 for char in route)):
        raise ModelError(400,'invalid_native_fetch','原生文件地址无效')
    raw_length=handler.headers.get_all('Content-Length',[])
    transfer=handler.headers.get_all('Transfer-Encoding',[])
    if (len(raw_length)>1 or len(transfer)>1 or raw_length and transfer
            or transfer and transfer[0].lower()!='chunked'):
        raise ModelError(400,'invalid_native_body','文件传输长度无效')
    try:
        length=int(raw_length[0]) if raw_length else None if transfer else 0
        if length is not None and length<0:raise ValueError()
    except ValueError as error:
        raise ModelError(400,'invalid_native_body','文件传输长度无效') from error
    remote_auth=handler.headers.get_all('X-Natsum-Remote-Auth',[])
    if remote_auth and not handler._account_token():
        raise ModelError(403,'remote_owner_mismatch','远控实例授权已失效')
    endpoint=handler._native_services().native_fetch_endpoint({'sessionId':session,
        'workspacePath':handler.server.workspace.root,'executor':executor},bridge=bridge,
        remote=bool(remote_auth or handler._header('X-Natsum-Client-Mode')=='web-remote-replayable'))
    target=urlsplit(endpoint['url'])
    if (target.scheme!='http' or target.hostname!='127.0.0.1' or not target.port
            or not isinstance(endpoint.get('token'),str) or not endpoint['token'].isascii()
            or not endpoint['token'].isalnum()):
        raise ModelError(502,'invalid_native_endpoint','原生文件服务地址无效')
    headers={key:value for key,value in handler.headers.items()
             if key.lower() not in _HOP and not key.lower().startswith(('x-natsum-','sec-fetch-'))}
    headers['Authorization']='Bearer '+endpoint['token']
    if length is not None:headers['Content-Length']=str(length)
    connection=http.client.HTTPConnection('127.0.0.1',target.port,timeout=180)
    response_started=False
    try:
        try:
            connection.request(method,parsed.path+('?' + parsed.query if parsed.query else ''),
                body=_chunks(handler,length) if method not in ('GET','HEAD') else None,
                headers=headers,encode_chunked=length is None)
        except BrokenPipeError:
            # A route may reject a length or target before consuming the body;
            # retain its original HTTP error instead of rewriting it to 502.
            pass
        response=connection.getresponse()
        handler.send_response(response.status)
        for key,value in response.getheaders():
            if key.lower() not in _HOP and key.lower()!='set-cookie':handler.send_header(key,value)
        handler.send_header('Cache-Control','no-store')
        handler.send_header('Access-Control-Allow-Origin',handler.server.origin)
        handler.send_header('Connection','close')
        handler.end_headers();response_started=True;handler.close_connection=True
        if method!='HEAD':
            while part:=response.read1(65536):
                handler.wfile.write(part);handler.wfile.flush()
    except (OSError,http.client.HTTPException) as error:
        if not response_started:
            raise ModelError(502,'native_fetch_failed','原生文件传输中断，未自动重试') from error
    finally:
        connection.close()
