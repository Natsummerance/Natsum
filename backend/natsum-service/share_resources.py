"""Stream original share multipart and artifacts to the fixed first-party site."""
import http.client
import re
from urllib.parse import parse_qs,urlencode,urlsplit
from deeksuck_auth import AuthError,DeekSuckBridge,SITE_COOKIE
from native_fetch import _chunks
from share_routes import BASE,IDENT,UUID,MAX_MULTIPART

PREFIX='/natsum-files/v1/natsum/shareDownload/'


def relay(handler,method,path,*,body=None,length=None,content_type=None):
    bridge=handler.server.deeksuck or DeekSuckBridge(8800)
    row=bridge._get(handler._account_token())
    target=bridge.target()
    from local_services import connection
    client=connection(target,timeout=180);started=False
    headers={'Origin':target['scheme']+'://'+urlsplit(target['url']).netloc,'Accept':'*/*'}
    if row:headers.update(Cookie=SITE_COOKIE+'='+row['site_cookie'],**{'X-CSRF-Token':row['csrf']})
    if content_type:headers['Content-Type']=content_type
    if length is not None:headers['Content-Length']=str(length)
    if method=='GET':
        for key in ('Range','If-Range'):
            if (value:=handler._header(key)) is not None:headers[key]=value
    try:
        try:client.request(method,target['prefix']+path,body=body,headers=headers,encode_chunked=body is not None and length is None)
        except BrokenPipeError:pass
        response=client.getresponse();handler.send_response(response.status)
        for key,value in response.getheaders():
            if key.lower() in {'content-type','content-length','content-disposition','content-range','accept-ranges'}:
                handler.send_header(key,value)
        handler.send_header('Cache-Control','private, no-store')
        handler.send_header('X-Content-Type-Options','nosniff')
        handler.send_header('Content-Security-Policy',"sandbox; default-src 'none'")
        handler.send_header('Connection','close');handler.end_headers();handler.close_connection=True;started=True
        while chunk:=response.read1(65536):handler.wfile.write(chunk);handler.wfile.flush()
    except (OSError,http.client.HTTPException) as error:
        if not started:raise AuthError(502,'share_transfer_failed','分享文件传输中断；没有自动重发') from error
    finally:client.close()


def upload(handler):
    if handler._header('X-Natsum-Intent')!='1' or handler._header('Sec-Fetch-Site') not in (None,'same-origin'):
        raise AuthError(403,'intent_required','请在工作台内确认分享附件')
    ident=handler._header('X-Natsum-Share-Preparation')
    if not isinstance(ident,str) or re.fullmatch(UUID,ident) is None:
        raise AuthError(400,'invalid_share_upload','分享准备标识无效')
    bridge=handler.server.deeksuck
    if bridge is None or bridge._get(handler._account_token()) is None:
        raise AuthError(401,'login_required','请先登录 DeekSuck 后发布分享')
    mime=handler._header('Content-Type')
    if (not isinstance(mime,str) or not mime.lower().startswith('multipart/form-data;')
            or len(mime)>512 or any(ord(char)<32 or ord(char)>126 for char in mime)):
        raise AuthError(400,'invalid_share_upload','分享附件必须沿用原 multipart 编码')
    lengths=handler.headers.get_all('Content-Length',[]);transfers=handler.headers.get_all('Transfer-Encoding',[])
    if (len(lengths)>1 or len(transfers)>1 or bool(lengths)==bool(transfers)
            or transfers and transfers[0].lower()!='chunked'):
        raise AuthError(400,'invalid_share_upload','分享附件长度无效')
    length=None
    if lengths:
        if not lengths[0].isascii() or not lengths[0].isdigit():raise AuthError(400,'invalid_share_upload','分享附件长度无效')
        length=int(lengths[0])
        if length>MAX_MULTIPART:raise AuthError(413,'share_upload_too_large','分享附件超过声明容量')
    def chunks():
        count=0
        for chunk in _chunks(handler,length):
            count+=len(chunk)
            if count>MAX_MULTIPART:raise AuthError(413,'share_upload_too_large','分享附件超过声明容量')
            yield chunk
    relay(handler,'POST',BASE+'/preparations/'+ident+'/artifacts',body=chunks(),length=length,content_type=mime)


def download(handler):
    parsed=urlsplit(handler.path);parts=parsed.path.removeprefix(PREFIX).split('/')
    if (not parsed.path.startswith(PREFIX) or len(parts)!=2 or re.fullmatch(IDENT,parts[0]) is None
            or re.fullmatch(IDENT,parts[1]) is None or len(parsed.query)>1024):
        raise AuthError(404,'share_not_found','分享文件不存在')
    if handler._header('Sec-Fetch-Site') not in (None,'same-origin'):
        raise AuthError(403,'forbidden','分享文件来源验证失败')
    if handler.headers.get_all('X-Natsum-Remote-Auth',[]) and handler._account_token() is None:
        raise AuthError(403,'remote_owner_mismatch','远控实例授权已失效')
    query=parse_qs(parsed.query,keep_blank_values=True)
    if set(query)-{'grant'} or 'grant' in query and (len(query['grant'])!=1 or re.fullmatch(UUID,query['grant'][0]) is None):
        raise AuthError(404,'share_not_found','分享文件授权无效')
    suffix='?'+urlencode({'grant':query['grant'][0]}) if query else ''
    relay(handler,'GET',BASE+'/'+parts[0]+'/artifacts/'+parts[1]+suffix)
