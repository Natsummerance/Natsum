"""Member feedback tickets and bounded, owned chunk uploads.

No anonymous credential/JWT/OSS emulation. Feedback is a declared member
feature; storage and upload IDs belong to this source, separate from works.
"""
import asyncio
from contextlib import contextmanager
from datetime import datetime,timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import threading
import time
import weakref
from uuid import UUID,uuid4
from fastapi import Request
from fastapi.responses import FileResponse
from .core import CoreError

PART_BYTES=8*1024*1024
MAX_OTHER=100*1024*1024
MAX_LOG=1024*1024*1024
STATUSES={'已提交','信息不足','已采纳','答复关闭','已归档','已拒绝','开发中','已解决','已上线'}
def now():return datetime.now(timezone.utc).isoformat()
def identifier(value):
    try:return str(UUID(value))
    except (ValueError,TypeError,AttributeError):raise CoreError('反馈记录不存在',404,'feedback_not_found') from None
def text(value,name,maximum,required=True):
    if not isinstance(value,str) or len(value)>maximum or required and not value.strip():raise CoreError(name+'格式无效',422,'invalid_feedback')
    return value.strip()


class FeedbackStore:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.spool=self.root/'uploads';self.spool.mkdir(exist_ok=True,mode=0o700)
        self.files=self.root/'files';self.files.mkdir(exist_ok=True,mode=0o700)
        self.path=self.root/'feedback.sqlite3';self.lock=threading.RLock()
        with self.db() as db:db.executescript('''
          CREATE TABLE IF NOT EXISTS tickets(id TEXT PRIMARY KEY,user_id INTEGER NOT NULL,reporter TEXT NOT NULL,payload TEXT NOT NULL,status TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY,ticket_id TEXT NOT NULL,user_id INTEGER NOT NULL,author TEXT NOT NULL,staff INTEGER NOT NULL,body TEXT NOT NULL,created_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS attachments(id INTEGER PRIMARY KEY,ticket_id TEXT NOT NULL,user_id INTEGER NOT NULL,message_id INTEGER,kind TEXT NOT NULL,name TEXT NOT NULL,mime TEXT NOT NULL,size INTEGER NOT NULL,sha256 TEXT NOT NULL,path TEXT NOT NULL,created_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY,user_id INTEGER NOT NULL,ticket_id TEXT NOT NULL,message_id INTEGER,kind TEXT NOT NULL,name TEXT NOT NULL,mime TEXT NOT NULL,total INTEGER NOT NULL,sha256 TEXT NOT NULL,next_part INTEGER NOT NULL,state TEXT NOT NULL,attachment_id INTEGER,touched REAL NOT NULL);
          CREATE TABLE IF NOT EXISTS parts(upload_id TEXT NOT NULL,part_index INTEGER NOT NULL,sha256 TEXT NOT NULL,size INTEGER NOT NULL,PRIMARY KEY(upload_id,part_index));
        ''')
        self.path.chmod(0o600)

    @contextmanager
    def db(self):
        with self.lock:
            connection=sqlite3.connect(self.path);connection.row_factory=sqlite3.Row
            try:
                with connection:yield connection
            finally:connection.close()

    def ticket(self,ident,user_id,admin=False):
        ident=identifier(ident)
        with self.db() as db:row=db.execute('SELECT * FROM tickets WHERE id=?'+('' if admin else ' AND user_id=?'),(ident,) if admin else (ident,int(user_id))).fetchone()
        if not row:raise CoreError('反馈记录不存在',404,'feedback_not_found')
        return dict(row)

    def create(self,user,data):
        title=text(data.get('title'),'标题',500);content=data.get('content')
        if not isinstance(content,dict) or content.get('category') not in {'bug','usage','feature','performance'}:raise CoreError('反馈类型无效',422,'invalid_feedback')
        text(content.get('description'),'说明',50000)
        if not isinstance(data.get('environment',{}),dict):raise CoreError('设备信息无效',422,'invalid_feedback')
        if data.get('contact') is not None:text(data['contact'],'联系方式',500,False)
        ident=str(uuid4());at=now()
        with self.db() as db:db.execute('INSERT INTO tickets VALUES(?,?,?,?,?,?,?)',(ident,int(user['id']),user.get('username',str(user['id'])),json.dumps({**data,'title':title},ensure_ascii=False),'已提交',at,at))
        return self.detail(ident,user['id'])

    def attachment_domain(self,row):
        return {'id':row['id'],'kind':row['kind'],'filename':row['name'],'size':row['size'],'sha256':row['sha256'],'redacted':False,'content_type':row['mime'],'download_url':'/api/harness/feedback/attachments/'+str(row['id']),'preview_url':None,'created_at':row['created_at']}

    def detail(self,ident,user_id,admin=False):
        row=self.ticket(ident,user_id,admin);payload=json.loads(row['payload'])
        with self.db() as db:
            files=[dict(item) for item in db.execute('SELECT * FROM attachments WHERE ticket_id=?',(row['id'],))]
            messages=[dict(item) for item in db.execute('SELECT * FROM messages WHERE ticket_id=? ORDER BY id',(row['id'],))]
        attachment=lambda item:{'attachment_id':str(item['id']),'file_name':item['name'],'kind':item['kind'],'sha256':item['sha256'],'size':item['size'],'content_type':item['mime'],'download_url':'/api/harness/feedback/attachments/'+str(item['id']),'created_at':item['created_at']}
        return {'ticket_id':row['id'],'title':payload['title'],'status':row['status'],'content':payload['content'],'environment':payload.get('environment',{}),'reporter_display':row['reporter'],'created_at':row['created_at'],'updated_at':row['updated_at'],
                'attachments':[attachment(item) for item in files if item['message_id'] is None],
                'messages':[{'message_id':str(item['id']),'ticket_id':row['id'],'sender_type':'staff' if item['staff'] else 'user','author_user_id':str(item['user_id']),'author_display_name':item['author'],'content':{'text':item['body']},'created_at':item['created_at'],'attachments':[attachment(file) for file in files if file['message_id']==item['id']]} for item in messages]}

    def comment(self,ident,user,data,admin=False):
        ticket=self.ticket(ident,user['id'],admin);value=text((data.get('content') or {}).get('text'),'回复',50000);at=now()
        with self.db() as db:
            result=db.execute('INSERT INTO messages(ticket_id,user_id,author,staff,body,created_at) VALUES(?,?,?,?,?,?)',(ticket['id'],int(user['id']),user.get('username',str(user['id'])),int(admin),value,at))
            db.execute('UPDATE tickets SET updated_at=? WHERE id=?',(at,ticket['id']));message_id=result.lastrowid
        return next(item for item in self.detail(ident,user['id'],admin)['messages'] if item['message_id']==str(message_id))

    def begin(self,user,data):
        ticket=self.ticket(data.get('ticket_id'),user['id']);kind=data.get('kind');size=data.get('total_bytes')
        if kind not in {'log','image','other'} or type(size) is not int or not 0<=size<=(MAX_LOG if kind=='log' else MAX_OTHER) or not re.fullmatch('[a-f0-9]{64}',str(data.get('sha256',''))):raise CoreError('附件声明无效或超出原容量',422,'invalid_feedback_upload')
        name=Path(text(data.get('file_name'),'文件名',500).replace('\\','/')).name;mime=text(data.get('content_type'),'文件类型',200)
        message_id=data.get('message_id')
        if message_id is not None:
            with self.db() as db:exists=db.execute('SELECT id FROM messages WHERE id=? AND ticket_id=?',(str(message_id),ticket['id'])).fetchone()
            if not exists:raise CoreError('回复不存在',404,'feedback_not_found')
        ident=str(uuid4())
        with self.db() as db:
            # Only idle, incomplete upload spools owned by this feature expire.
            for stale in db.execute("SELECT id FROM uploads WHERE state='uploading' AND touched<?",(time.time()-3600,)).fetchall():
                (self.spool/stale['id']).unlink(missing_ok=True);db.execute("UPDATE uploads SET state='expired' WHERE id=?",(stale['id'],))
            reserved=db.execute("SELECT coalesce(sum(total),0) FROM uploads WHERE state='uploading'").fetchone()[0]
            if shutil.disk_usage(self.root).free<reserved+size:raise CoreError('反馈存储空间不足',507,'feedback_storage_full')
            fd=os.open(self.spool/ident,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
            try:db.execute('INSERT INTO uploads VALUES(?,?,?,?,?,?,?,?,?,0,\'uploading\',NULL,?)',(ident,int(user['id']),ticket['id'],int(message_id) if message_id is not None else None,kind,name,mime,size,data['sha256'],time.time()))
            except Exception:(self.spool/ident).unlink(missing_ok=True);raise
        return {'uploadId':ident,'partBytes':PART_BYTES,'nextPartIndex':0,'state':'uploading'}

    def upload(self,ident,user_id):
        ident=identifier(ident)
        with self.db() as db:row=db.execute('SELECT * FROM uploads WHERE id=? AND user_id=?',(ident,int(user_id))).fetchone()
        if not row:raise CoreError('上传不存在',404,'feedback_upload_not_found')
        return dict(row)

    def complete(self,ident,user_id):
        row=self.upload(ident,user_id)
        if row['state']=='committed':
            with self.db() as db:return self.attachment_domain(db.execute('SELECT * FROM attachments WHERE id=?',(row['attachment_id'],)).fetchone())
        path=self.spool/row['id']
        if row['state']!='uploading' or row['next_part']!=(row['total']+PART_BYTES-1)//PART_BYTES or not path.is_file() or path.stat().st_size!=row['total']:raise CoreError('附件尚未完整上传',409,'feedback_upload_incomplete')
        digest=hashlib.sha256()
        with path.open('rb') as stream:
            while chunk:=stream.read(1024*1024):digest.update(chunk)
        if digest.hexdigest()!=row['sha256']:raise CoreError('附件完整性校验失败',409,'feedback_upload_integrity')
        target=self.files/row['id'];at=now()
        with self.db() as db:
            os.replace(path,target)
            try:
                result=db.execute('INSERT INTO attachments(ticket_id,user_id,message_id,kind,name,mime,size,sha256,path,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)',(row['ticket_id'],row['user_id'],row['message_id'],row['kind'],row['name'],row['mime'],row['total'],row['sha256'],str(target),at))
                db.execute("UPDATE uploads SET state='committed',attachment_id=?,touched=? WHERE id=?",(result.lastrowid,time.time(),row['id']))
                db.execute('UPDATE tickets SET updated_at=? WHERE id=?',(at,row['ticket_id']))
                value=self.attachment_domain(db.execute('SELECT * FROM attachments WHERE id=?',(result.lastrowid,)).fetchone())
            except Exception:
                os.replace(target,path);raise
        return value

    def abort(self,ident,user_id):
        row=self.upload(ident,user_id)
        if row['state']=='committed':return {'state':'committed','attachmentId':row['attachment_id']}
        (self.spool/row['id']).unlink(missing_ok=True)
        with self.db() as db:db.execute("UPDATE uploads SET state='aborted',touched=? WHERE id=?",(time.time(),row['id']))
        return {'state':'aborted'}


def register_harness_feedback_routes(app,gateway):
    owner=FeedbackStore(gateway.state/'harness-feedback');locks=weakref.WeakValueDictionary()
    def lock(ident):return locks.setdefault(ident,asyncio.Lock())
    async def body(request):
        raw=await request.body()
        if len(raw)>256*1024:raise CoreError('反馈请求过大',413,'feedback_request_too_large')
        try:value=json.loads(raw)
        except ValueError:raise CoreError('请求格式无效',422,'invalid_feedback') from None
        if not isinstance(value,dict):raise CoreError('请求格式无效',422,'invalid_feedback')
        return value
    def envelope(value):return {'code':0,'data':value}

    @app.get('/api/harness/feedback/capabilities')
    async def capabilities():return {'member':True,'anonymous':False,'partBytes':PART_BYTES,'maxAttachmentBytes':MAX_OTHER,'maxLogBytes':MAX_LOG}

    @app.post('/api/harness/feedback/ticket')
    async def create(request:Request):
        _,user=await gateway.member(request);return envelope(owner.create(user,await body(request)))

    @app.get('/api/harness/feedback/ticket')
    async def listing(request:Request):
        _,user=await gateway.member(request)
        try:limit=int(request.query_params.get('limit',50));offset=int(request.query_params.get('offset',0))
        except ValueError:raise CoreError('分页参数无效',422,'invalid_feedback') from None
        if not 0<=limit<=200 or offset<0:raise CoreError('分页参数无效',422,'invalid_feedback')
        filters=['user_id=?'];args=[int(user['id'])]
        for query,sql in [('status','status=?'),('type',"json_extract(payload,'$.content.category')=?")]:
            if request.query_params.get(query):filters.append(sql);args.append(request.query_params[query])
        with owner.db() as db:
            where=' AND '.join(filters);total=db.execute('SELECT count(*) FROM tickets WHERE '+where,args).fetchone()[0]
            ids=[row['id'] for row in db.execute('SELECT id FROM tickets WHERE '+where+' ORDER BY updated_at DESC LIMIT ? OFFSET ?',[*args,limit,offset])]
        return envelope({'items':[owner.detail(ident,user['id']) for ident in ids],'total':total})

    @app.get('/api/harness/feedback/ticket/{ident}')
    async def details(ident:str,request:Request):
        _,user=await gateway.member(request);return envelope(owner.detail(ident,user['id']))

    @app.post('/api/harness/feedback/ticket/{ident}/message')
    async def comment(ident:str,request:Request):
        _,user=await gateway.member(request);return envelope(owner.comment(ident,user,await body(request)))

    @app.post('/api/harness/feedback/uploads')
    async def begin(request:Request):
        _,user=await gateway.member(request);return await asyncio.to_thread(owner.begin,user,await body(request))

    @app.post('/api/harness/feedback/uploads/{ident}/parts/{index}')
    async def part(ident:str,index:int,request:Request):
        _,user=await gateway.member(request);identifier(ident)
        async with lock(ident):
            row=owner.upload(ident,user['id'])
            if row['state']!='uploading' or index<0 or index>row['next_part']:raise CoreError('上传进度冲突',409,'feedback_upload_progress')
            expected=min(PART_BYTES,row['total']-index*PART_BYTES)
            if expected<=0:raise CoreError('附件片段无效',422,'invalid_feedback_upload')
            received=0;digest=hashlib.sha256();path=owner.spool/ident;offset=index*PART_BYTES;replay=index<row['next_part']
            try:
                with path.open('r+b') as stream:
                    stream.seek(offset)
                    async for chunk in request.stream():
                        received+=len(chunk)
                        if received>expected:raise CoreError('片段超出容量',413,'feedback_part_too_large')
                        digest.update(chunk)
                        if not replay:stream.write(chunk)
                    if received!=expected or await request.is_disconnected():raise CoreError('片段未完整接收',409,'feedback_part_incomplete')
                    if not replay:stream.flush();os.fsync(stream.fileno())
                with owner.db() as db:
                    if replay:
                        old=db.execute('SELECT * FROM parts WHERE upload_id=? AND part_index=?',(ident,index)).fetchone()
                        if not old or old['sha256']!=digest.hexdigest() or old['size']!=received:raise CoreError('重传片段不一致',409,'feedback_part_conflict')
                    else:
                        db.execute('INSERT INTO parts VALUES(?,?,?,?)',(ident,index,digest.hexdigest(),received));db.execute('UPDATE uploads SET next_part=?,touched=? WHERE id=?',(index+1,time.time(),ident))
                return {'nextPartIndex':row['next_part'] if replay else index+1}
            except BaseException:
                if not replay and path.exists():
                    with path.open('r+b') as stream:stream.truncate(offset)
                raise

    @app.post('/api/harness/feedback/uploads/{ident}/complete')
    async def complete(ident:str,request:Request):
        _,user=await gateway.member(request);identifier(ident)
        async with lock(ident):return await asyncio.to_thread(owner.complete,ident,user['id'])

    @app.post('/api/harness/feedback/uploads/{ident}/abort')
    async def abort(ident:str,request:Request):
        _,user=await gateway.member(request);identifier(ident)
        async with lock(ident):return owner.abort(ident,user['id'])

    @app.get('/api/harness/feedback/attachments/{ident}')
    async def download(ident:int,request:Request):
        _,user=await gateway.member(request)
        with owner.db() as db:row=db.execute('SELECT * FROM attachments WHERE id=? AND user_id=?',(ident,int(user['id']))).fetchone()
        if not row:raise CoreError('附件不存在',404,'feedback_not_found')
        path=Path(row['path'])
        if path.parent!=owner.files or not path.is_file():raise CoreError('附件不存在',404,'feedback_not_found')
        with path.open('rb') as stream:head=stream.read(16)
        image=('image/png' if head.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg' if head.startswith(b'\xff\xd8\xff') else 'image/gif' if head[:6] in (b'GIF87a',b'GIF89a') else 'image/webp' if head.startswith(b'RIFF') and head[8:12]==b'WEBP' else None) if row['kind']=='image' else None
        return FileResponse(path,filename=row['name'],media_type=image or 'application/octet-stream',content_disposition_type='inline' if image else 'attachment',headers={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'; sandbox"})

    @app.get('/api/admin/harness/feedback/ticket/{ident}')
    async def admin_detail(ident:str,request:Request):
        _,user=await gateway.member(request,admin=True);return envelope(owner.detail(ident,user['id'],True))

    @app.post('/api/admin/harness/feedback/ticket/{ident}/message')
    async def admin_comment(ident:str,request:Request):
        _,user=await gateway.member(request,admin=True);return envelope(owner.comment(ident,user,await body(request),True))

    @app.patch('/api/admin/harness/feedback/ticket/{ident}')
    async def admin_status(ident:str,request:Request):
        _,user=await gateway.member(request,admin=True);ticket=owner.ticket(ident,user['id'],True);data=await body(request)
        if data.get('status') not in STATUSES:raise CoreError('反馈状态无效',422,'invalid_feedback')
        with owner.db() as db:db.execute('UPDATE tickets SET status=?,updated_at=? WHERE id=?',(data['status'],now(),ticket['id']))
        return envelope(owner.detail(ident,user['id'],True))

    return owner
