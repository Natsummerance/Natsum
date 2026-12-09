"""Pass one bounded feedback part to the bound DeekSuck account as bytes."""
import http.client
import re
from urllib.parse import urlsplit
from deeksuck_auth import AuthError, SITE_COOKIE
from native_fetch import _chunks

MAX_PART=8*1024*1024


def feedback_part(handler):
    if handler._header('X-Natsum-Intent')!='1' or handler._header('Sec-Fetch-Site') not in (None,'same-origin'):
        raise AuthError(403,'intent_required','请在工作台内上传反馈附件')
    upload=handler._header('X-Natsum-Feedback-Upload')
    index=handler._header('X-Natsum-Feedback-Part')
    if (not isinstance(upload,str) or re.fullmatch(r'(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})',upload) is None
            or not isinstance(index,str) or re.fullmatch(r'[0-9]{1,4}',index) is None):
        raise AuthError(400,'invalid_feedback_part','反馈附件分片无效')
    lengths=handler.headers.get_all('Content-Length',[])
    transfers=handler.headers.get_all('Transfer-Encoding',[])
    if (len(lengths)>1 or len(transfers)>1 or lengths and transfers or not lengths and not transfers
            or transfers and transfers[0].lower()!='chunked'):
        raise AuthError(400,'invalid_feedback_part','反馈附件长度无效')
    length=None
    if lengths:
        if not lengths[0].isascii() or not lengths[0].isdigit():raise AuthError(400,'invalid_feedback_part','反馈附件长度无效')
        length=int(lengths[0])
        if length>MAX_PART:raise AuthError(413,'feedback_part_too_large','反馈附件分片超过 8 MiB')
    bridge=handler.server.deeksuck
    row=bridge._get(handler._account_token()) if bridge is not None else None
    if not row:raise AuthError(401,'login_required','请先登录 DeekSuck 账号')
    from local_services import connection
    target=bridge.target();client=connection(target,timeout=180)
    headers={'Origin':f'{target["scheme"]}://{urlsplit(target["url"]).netloc}',
        'Cookie':SITE_COOKIE+'='+row['site_cookie'],'X-CSRF-Token':row['csrf'],
        'Content-Type':'application/octet-stream','Accept':'application/json'}
    if length is not None:headers['Content-Length']=str(length)
    def parts():
        count=0
        for chunk in _chunks(handler,length):
            count+=len(chunk)
            if count>MAX_PART:raise AuthError(413,'feedback_part_too_large','反馈附件分片超过 8 MiB')
            yield chunk
    started=False
    try:
        try:client.request('POST',target['prefix']+'/api/harness/feedback/uploads/'+upload+'/parts/'+index,
                body=parts(),headers=headers,encode_chunked=length is None)
        except BrokenPipeError:pass
        response=client.getresponse()
        handler.send_response(response.status)
        handler.send_header('Content-Type',response.getheader('Content-Type','application/json'))
        handler.send_header('Cache-Control','no-store')
        handler.send_header('Connection','close')
        handler.end_headers();started=True;handler.close_connection=True
        while chunk:=response.read1(65536):handler.wfile.write(chunk);handler.wfile.flush()
    except (OSError,http.client.HTTPException) as error:
        if not started:raise AuthError(502,'feedback_upload_failed','反馈附件传输中断，未自动重发') from error
    finally:client.close()
