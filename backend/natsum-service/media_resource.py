"""Authenticated stream from the original Host media Range proxy."""
import hashlib
import http.client
import re
from urllib.parse import urlsplit
from deeksuck_auth import LOCAL_COOKIE
from omlx import ModelError

PREFIX='/natsum-files/v1/natsum/media/'


def serve(handler):
    parsed=urlsplit(handler.path)
    parts=parsed.path.removeprefix(PREFIX).split('/')
    if (not parsed.path.startswith(PREFIX) or len(parts)!=2 or parsed.query
            or any(re.fullmatch('[a-f0-9]{64}',part) is None for part in parts)):
        raise ModelError(404,'media_preview_not_found','媒体预览不存在')
    if handler._header('Sec-Fetch-Site') not in (None,'same-origin'):
        raise ModelError(403,'forbidden','媒体预览来源验证失败')
    token=handler._account_token()
    if handler.headers.get_all('X-Natsum-Remote-Auth',[]) and token is None:
        raise ModelError(403,'remote_owner_mismatch','远控实例授权已失效')
    row=handler.server.deeksuck._get(token) if handler.server.deeksuck else None
    account={'cookie':LOCAL_COOKIE+'='+token,'userId':row['user']['id'],'origin':row['origin']} if row else None
    owner=getattr(handler.server,'owner',handler.server)
    with owner.workspace_contexts_lock:
        contexts=[owner,*list(owner.workspace_contexts.contexts.values())] if owner.workspace_contexts else [owner]
        context=next((context for context in contexts if hashlib.sha256(context.workspace.root.encode()).hexdigest()==parts[0]),None)
    worker=context.local_features if context else None
    if worker is None:raise ModelError(404,'media_preview_not_found','媒体预览已释放')
    try:target=worker.media_resource({'token':parts[1]},account)
    except ModelError as error:
        if error.code=='media_preview_not_found':raise ModelError(404,error.code,'媒体预览已释放') from error
        raise
    url=urlsplit(target['url'])
    if (url.scheme!='http' or url.hostname!='127.0.0.1' or not url.port
            or url.username or url.password or url.path!='/__gloom_media/'+parts[1]
            or url.query or url.fragment):
        raise ModelError(502,'invalid_media_resource','媒体预览租约地址无效')
    connection=http.client.HTTPConnection('127.0.0.1',url.port,timeout=90);started=False
    try:
        headers={key:value for key in ('Range','If-Range','If-Modified-Since','If-None-Match') if (value:=handler._header(key)) is not None}
        connection.request('GET',url.path,headers=headers);response=connection.getresponse()
        handler.send_response(response.status)
        for key,value in response.getheaders():
            if key.lower() not in {'connection','transfer-encoding','keep-alive','set-cookie','cache-control'}:
                handler.send_header(key,value)
        handler.send_header('Cache-Control','private, no-store')
        handler.send_header('Connection','close');handler.end_headers();handler.close_connection=True;started=True
        while chunk:=response.read1(65536):handler.wfile.write(chunk);handler.wfile.flush()
    except (OSError,http.client.HTTPException) as error:
        if not started:raise ModelError(502,'media_resource_unavailable','媒体预览传输中断') from error
    finally:connection.close()
