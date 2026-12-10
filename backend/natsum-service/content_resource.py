"""Same-origin stream of an active original lease for published public content."""
import http.client
import re
from urllib.parse import unquote,urlsplit
from omlx import ModelError

PREFIX='/natsum-files/v1/natsum/content/'


def serve(handler):
    parsed=urlsplit(handler.path)
    if not parsed.path.startswith(PREFIX):return False
    suffix=parsed.path[len(PREFIX):]
    lease,separator,raw_path=suffix.partition('/')
    if (not separator or re.fullmatch(r'[A-Za-z0-9_-]{8,128}',lease) is None
            or len(raw_path)>8192 or len(parsed.query)>8192
            or any(ord(char)<32 or ord(char)>126 for char in parsed.query)):
        raise ModelError(404,'content_lease_not_found','发布内容资源不存在')
    try:path=unquote(raw_path,errors='strict')
    except UnicodeError:raise ModelError(404,'content_lease_not_found','发布内容资源不存在') from None
    worker=handler.server.local_features
    if worker is None:raise ModelError(404,'content_lease_not_found','发布内容资源已释放')
    try:target=worker.content_lease({'leaseId':lease,'path':path})
    except ModelError as error:
        if error.code in ('content_lease_not_found','invalid_content_resource'):
            raise ModelError(404,error.code,'发布内容资源已释放') from error
        raise
    url=urlsplit(target['url'])
    if (url.scheme!='http' or url.hostname!='127.0.0.1' or not url.port or url.username
            or url.password or url.query or url.fragment or not url.path.startswith('/'+lease+'/')):
        raise ModelError(502,'invalid_content_resource','发布内容租约地址无效')
    connection=http.client.HTTPConnection('127.0.0.1',url.port,timeout=30)
    started=False
    try:
        connection.request('GET',url.path+('?' + parsed.query if parsed.query else ''))
        response=connection.getresponse()
        handler.send_response(response.status)
        for key,value in response.getheaders():
            if key.lower() not in {'connection','transfer-encoding','keep-alive','set-cookie'}:
                handler.send_header(key,value)
        handler.send_header('Connection','close');handler.end_headers()
        handler.close_connection=True;started=True
        while chunk:=response.read1(65536):handler.wfile.write(chunk);handler.wfile.flush()
    except (OSError,http.client.HTTPException) as error:
        if not started:raise ModelError(502,'content_resource_unavailable','发布内容资源暂不可用') from error
    finally:connection.close()
    return True
