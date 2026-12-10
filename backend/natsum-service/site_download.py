"""Stream a private feedback attachment under its actual DeekSuck identity."""
import http.client
import re
from urllib.parse import urlsplit
from deeksuck_auth import AuthError,SITE_COOKIE

PREFIX='/natsum-files/v1/natsum/feedbackDownload/'


def feedback_attachment(handler):
    parsed=urlsplit(handler.path)
    ident=parsed.path.removeprefix(PREFIX)
    if (not parsed.path.startswith(PREFIX) or re.fullmatch(r'[1-9][0-9]{0,18}',ident) is None
            or parsed.query or parsed.fragment):
        raise AuthError(404,'feedback_not_found','反馈附件不存在')
    if handler._header('Sec-Fetch-Site') not in (None,'same-origin'):
        raise AuthError(403,'forbidden','反馈附件来源验证失败')
    bridge=handler.server.deeksuck
    row=bridge._get(handler._account_token()) if bridge is not None else None
    if not row:raise AuthError(401,'login_required','请先登录 DeekSuck 账号')
    from local_services import connection
    target=bridge.target();client=connection(target,timeout=180);started=False
    try:
        client.request('GET',target['prefix']+'/api/harness/feedback/attachments/'+ident,
                       headers={'Cookie':SITE_COOKIE+'='+row['site_cookie'],'Accept':'*/*'})
        response=client.getresponse()
        handler.send_response(response.status)
        for key,value in response.getheaders():
            if key.lower() in {'content-type','content-length','content-disposition','content-range','accept-ranges'}:
                handler.send_header(key,value)
        handler.send_header('Cache-Control','private, no-store')
        handler.send_header('X-Content-Type-Options','nosniff')
        handler.send_header('Content-Security-Policy',"default-src 'none'; sandbox")
        handler.send_header('Connection','close');handler.end_headers()
        handler.close_connection=True;started=True
        while chunk:=response.read1(65536):handler.wfile.write(chunk);handler.wfile.flush()
    except (OSError,http.client.HTTPException) as error:
        if not started:raise AuthError(502,'feedback_download_failed','反馈附件下载中断') from error
    finally:client.close()
