"""Confirmed, independent public conversation projections and owned artifacts.

No private conversation/database reader, Gloom cloud, fake token or secret
scanner. The original source schemas/projection/canonical hashes validate every
publication. Upload and import grants are actual persisted source capabilities.
"""
import asyncio
import base64
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
import time
from urllib.parse import quote, urlsplit
from uuid import UUID, uuid4

from fastapi import Request
from fastapi.responses import FileResponse, JSONResponse
from .core import CoreError
from .harness_source import harness_source_root

PREFIX='/api/harness/shares'
POLICY=json.loads((Path(__file__).parent/'defaults/natsum-share-policy-v1.json').read_text())
MAX_MULTIPART=POLICY['max_artifact_bytes']+256*1024
IDENTIFIER=re.compile(r'^[A-Za-z0-9._~-]{1,128}$')

class ShareError(Exception):
    def __init__(self,message,status=422,code=3204):self.message=message;self.status=status;self.code=code

def milliseconds():return int(time.time()*1000)
def ident(value):
    if not isinstance(value,str) or not IDENTIFIER.fullmatch(value):raise ShareError('分享记录不存在',404,3211)
    return value
def uuid(value):
    try:return str(UUID(value))
    except (ValueError,TypeError,AttributeError):raise ShareError('分享记录不存在',404,3211) from None

def validate_share(kind,value,artifacts=None):
    """Pinned editable original JS owns Zod, public projection and JSON hashing."""
    source=harness_source_root()/'backend/natsum-core/share-validate.mjs'
    node=os.environ.get('NATSUM_NODE') or shutil.which('node')
    if not source.is_file() or not node:raise ShareError('分享原生格式校验器不可用',503,3217)
    try:
        result=subprocess.run([node,str(source)],input=json.dumps({'kind':kind,'value':value,'artifacts':artifacts or []},ensure_ascii=False,allow_nan=False),text=True,capture_output=True,timeout=20)
        parsed=json.loads(result.stdout)
    except (ValueError,OSError,subprocess.TimeoutExpired):raise ShareError('分享格式校验服务不可用',503,3217) from None
    if result.returncode or not parsed.get('valid'):raise ShareError('分享公开投影、附件引用或完整性校验失败',422,3205)
    return parsed

def content_matches(kind,extension,data):
    if kind=='pdf':return data.startswith(b'%PDF-')
    if kind in {'pptx','docx','xlsx'}:return data.startswith(b'PK\x03\x04')
    if kind=='image':
        return (extension=='png' and data.startswith(b'\x89PNG\r\n\x1a\n') or extension in {'jpg','jpeg'} and data.startswith(b'\xff\xd8\xff') or extension=='webp' and data.startswith(b'RIFF') and data[8:12]==b'WEBP')
    if kind in {'text','md','html'}:
        try:data.decode('utf-8');return b'\0' not in data
        except UnicodeError:return False
    return False

class ShareStore:
    def __init__(self,root,origin,validator=validate_share,now=milliseconds):
        parsed=urlsplit(origin)
        if parsed.scheme not in {'http','https'} or not parsed.netloc or parsed.path not in {'','/'} or parsed.query or parsed.fragment or parsed.username or parsed.password:raise ValueError('Actual canonical DeekSuck origin is required')
        self.origin=origin.rstrip('/');self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.files=self.root/'artifacts';self.files.mkdir(exist_ok=True,mode=0o700)
        self.path=self.root/'shares.sqlite3';self.lock=threading.RLock();self.validator=validator;self.now=now
        with self.db() as db:db.executescript('''
          CREATE TABLE IF NOT EXISTS preparations(id TEXT PRIMARY KEY,user_id INTEGER NOT NULL,client_id TEXT NOT NULL,request TEXT NOT NULL,created INTEGER NOT NULL,expires INTEGER NOT NULL,share_id TEXT,UNIQUE(user_id,client_id));
          CREATE TABLE IF NOT EXISTS artifacts(preparation_id TEXT NOT NULL,id TEXT NOT NULL,descriptor TEXT NOT NULL,path TEXT NOT NULL,PRIMARY KEY(preparation_id,id));
          CREATE TABLE IF NOT EXISTS shares(id TEXT PRIMARY KEY,code TEXT UNIQUE NOT NULL,user_id INTEGER NOT NULL,preparation_id TEXT NOT NULL,title TEXT NOT NULL,access TEXT NOT NULL,state TEXT NOT NULL,created INTEGER NOT NULL,expires INTEGER NOT NULL,payload TEXT NOT NULL,source_session_id TEXT);
          CREATE TABLE IF NOT EXISTS grants(id TEXT PRIMARY KEY,share_id TEXT NOT NULL,user_id INTEGER,request_id TEXT,kind TEXT NOT NULL,expires INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0);
          CREATE UNIQUE INDEX IF NOT EXISTS grant_requests ON grants(share_id,user_id,request_id) WHERE request_id IS NOT NULL;
        ''')
        self.path.chmod(0o600)

    @contextmanager
    def db(self):
        with self.lock:
            db=sqlite3.connect(self.path);db.row_factory=sqlite3.Row
            try:
                with db:yield db
            finally:db.close()

    def preparation(self,value,user_id,db):
        row=db.execute('SELECT * FROM preparations WHERE id=? AND user_id=?',(uuid(value),int(user_id))).fetchone()
        if not row:raise ShareError('发布准备不存在',404,3211)
        if not row['share_id'] and row['expires']<=self.now():raise ShareError('发布准备已过期',410,3212)
        return row

    def record(self,row):return {'share_code':row['code'],'share_url':self.origin+'/cn/share/'+row['code'],'access_mode':row['access'],'expires_at':row['expires']}

    def prepare(self,user_id,value):
        parsed=self.validator('preparation',value)['value']
        if len(parsed['title'])>500 or len(parsed['client_request_id'])>128:raise ShareError('分享标题或请求标识过长')
        ttl=parsed.get('ttl_ms',POLICY['ttl_ms'])
        if not POLICY['min_ttl_ms']<=ttl<=POLICY['max_ttl_ms'] or parsed['artifact_count']>POLICY['max_artifact_count']:raise ShareError('分享有效期或附件数量超过声明上限',413,3209)
        encoded=json.dumps(parsed,ensure_ascii=False,sort_keys=True)
        with self.db() as db:
            row=db.execute('SELECT * FROM preparations WHERE user_id=? AND client_id=?',(int(user_id),parsed['client_request_id'])).fetchone()
            if row:
                if row['request']!=encoded:raise ShareError('同一发布请求的内容已变化，请重新创建',409,3204)
                row=self.preparation(row['id'],user_id,db)
            else:
                if db.execute('SELECT count(*) FROM preparations WHERE user_id=? AND share_id IS NULL AND expires>?',(int(user_id),self.now())).fetchone()[0]>=20:raise ShareError('未完成的发布过多，请稍后重试',429,3002)
                row={'id':str(uuid4()),'expires':self.now()+3600000,'share_id':None}
                db.execute('INSERT INTO preparations VALUES(?,?,?,?,?,?,NULL)',(row['id'],int(user_id),parsed['client_request_id'],encoded,self.now(),row['expires']))
            result={'preparation_id':row['id'],'access_mode':parsed['access_mode'],'expires_at':row['expires'],'status':'preparing'}
            if row['share_id']:
                share=db.execute('SELECT * FROM shares WHERE id=?',(row['share_id'],)).fetchone()
                if share['state']=='deleted':raise ShareError('分享已删除',404,3211)
                result.update(status='confirmed',share=self.record(share))
            return result

    def validate_artifact(self,value):
        descriptor=self.validator('artifact',value)['value'];kind=descriptor['artifact_type'];extension=descriptor['extension'].lower().lstrip('.')
        allowed=next((item for item in POLICY['allowed_artifacts'] if item['type']==kind),None)
        if not allowed or extension not in allowed['extensions'] or descriptor['mime_type'] not in allowed['mime_types']:raise ShareError('附件类型不允许发布',422,3208)
        if descriptor.get('original_path') is not None:raise ShareError('公开附件不能包含本机路径',422,3207)
        if descriptor['ref']!='gloom-artifact://share/'+descriptor['artifact_id']:raise ShareError('公开附件标识无效',422,3207)
        if descriptor['size_bytes']>POLICY['max_artifact_bytes']:raise ShareError('附件超出声明上限',413,3209)
        ident(descriptor['artifact_id']);return descriptor

    def store_artifact(self,preparation_id,user_id,descriptor,source):
        # The HTTP parser spools the file, then this transaction validates and
        # copies only that file into the independent owned artifact namespace.
        size=descriptor['size_bytes'];digest=hashlib.sha256();head=b'';actual=0
        temporary=self.files/('.upload-'+str(uuid4()))
        try:
            with self.db() as db:
                prep=self.preparation(preparation_id,user_id,db)
                if prep['share_id']:raise ShareError('分享已确认，附件不可变更',409,3204)
                existing=db.execute('SELECT * FROM artifacts WHERE preparation_id=? AND id=?',(prep['id'],descriptor['artifact_id'])).fetchone()
                rows=db.execute('SELECT descriptor FROM artifacts WHERE preparation_id=?',(prep['id'],)).fetchall()
                others=[json.loads(row[0]) for row in rows]
                if not existing and len(others)>=json.loads(prep['request'])['artifact_count']:raise ShareError('附件数量超过发布声明',413,3209)
                total=sum(item['size_bytes'] for item in others if item['artifact_id']!=descriptor['artifact_id'])+size
                if total>POLICY['max_total_artifact_bytes']:raise ShareError('附件总容量超过声明上限',413,3209)
                if shutil.disk_usage(self.root).free<size+64*1024*1024:raise ShareError('发布存储空间不足',503,3217)
                with open(temporary,'xb') as output:
                    os.chmod(temporary,0o600)
                    while chunk:=source.read(1024*1024):
                        actual+=len(chunk)
                        if actual>size:raise ShareError('附件实际大小与声明不符',422,3208)
                        if not head:head=chunk[:32]
                        digest.update(chunk);output.write(chunk)
                if actual!=size or digest.hexdigest()!=descriptor['sha256']:raise ShareError('附件实际大小或哈希与声明不符',422,3208)
                extension=descriptor['extension'].lower().lstrip('.')
                # Text validity requires the whole UTF-8 file, matching the
                # original importer's own validation; other formats use magic.
                checked=temporary.read_bytes() if descriptor['artifact_type'] in {'text','md','html'} else head
                if not content_matches(descriptor['artifact_type'],extension,checked):raise ShareError('附件内容与声明格式不符',422,3208)
                encoded=json.dumps(descriptor,ensure_ascii=False,sort_keys=True)
                if existing:
                    if existing['descriptor']!=encoded:raise ShareError('已上传附件不可覆盖',409,3204)
                else:
                    path=self.files/str(uuid4());os.replace(temporary,path)
                    try:db.execute('INSERT INTO artifacts VALUES(?,?,?,?)',(prep['id'],descriptor['artifact_id'],encoded,path.name))
                    except BaseException:path.unlink(missing_ok=True);raise
                return {'artifact_id':descriptor['artifact_id'],'size_bytes':size,'sha256':descriptor['sha256'],'status':'uploaded','safety_status':'format_and_hash_checked'}
        finally:temporary.unlink(missing_ok=True)

    def confirm(self,preparation_id,user_id,value):
        with self.db() as db:
            prep=self.preparation(preparation_id,user_id,db);request=json.loads(prep['request'])
            artifacts=[json.loads(row[0]) for row in db.execute('SELECT descriptor FROM artifacts WHERE preparation_id=?',(prep['id'],))]
            if len(artifacts)!=request['artifact_count']:raise ShareError('附件尚未上传完整',409,3210)
            parsed=self.validator('confirm',value,artifacts)
            if parsed['sha256']!=request['payload_sha256']:raise ShareError('确认内容与发布准备摘要不符',422,3205)
            payload=parsed['value'];encoded=json.dumps(payload,ensure_ascii=False)
            if len(encoded.encode())>POLICY['max_payload_bytes'] or len(payload['projection']['rows'])>POLICY['max_rows']:raise ShareError('公开投影超过声明上限',413,3209)
            if prep['share_id']:
                row=db.execute('SELECT * FROM shares WHERE id=?',(prep['share_id'],)).fetchone()
                if row['state']=='deleted':raise ShareError('分享已删除',404,3211)
                return self.record(row)
            at=self.now();share_id=str(uuid4());code=base64.urlsafe_b64encode(os.urandom(24)).decode().rstrip('=')
            db.execute('INSERT INTO shares VALUES(?,?,?,?,?,?,?,?,?,?,?)',(share_id,code,int(user_id),prep['id'],request['title'],request['access_mode'],'active',at,at+request.get('ttl_ms',POLICY['ttl_ms']),encoded,request.get('source_session_id')))
            db.execute('UPDATE preparations SET share_id=? WHERE id=?',(share_id,prep['id']))
            return self.record(db.execute('SELECT * FROM shares WHERE id=?',(share_id,)).fetchone())

    def available(self,code,user_id,db):
        row=db.execute('SELECT * FROM shares WHERE code=?',(ident(code),)).fetchone()
        if not row or row['state']=='deleted' or row['access']=='private' and row['user_id']!=user_id:raise ShareError('分享不存在或当前账号无权访问',404,3211)
        if row['state']=='revoked':raise ShareError('分享已停止',410,3218)
        if row['expires']<=self.now():raise ShareError('分享已过期',410,3212)
        return row

    def view(self,code,user_id,continuation=None):
        with self.db() as db:
            row=self.available(code,user_id,db)
            if continuation is not None and row['access']=='public_readonly':raise ShareError('该分享仅允许预览',403,3214)
            request_id=None
            if continuation is not None:
                request_id=self.validator('continuation',continuation)['value']['client_request_id']
                if len(request_id)>128:raise ShareError('导入请求标识过长')
            grant=None
            if request_id:
                grant=db.execute('SELECT * FROM grants WHERE share_id=? AND user_id IS ? AND request_id=?',(row['id'],user_id,request_id)).fetchone()
                if grant and (grant['expires']<=self.now() or grant['revoked']):grant=None;request_id=None
            if grant is None:
                grant={'id':str(uuid4()),'expires':min(row['expires'],self.now()+300000)}
                db.execute('INSERT INTO grants VALUES(?,?,?,?,?,?,0)',(grant['id'],row['id'],user_id,request_id,'import' if continuation is not None else 'preview',grant['expires']))
            payload=json.loads(row['payload']);result={'schema_version':1,'share':{'title':row['title'],'access_mode':row['access'],'created_at':row['created'],'expires_at':row['expires']},'rows':payload['projection']['rows'],'integrity':payload['integrity'],'artifacts':[]}
            if 'content_blocks' in payload['projection']:result['content_blocks']=payload['projection']['content_blocks']
            for item in db.execute('SELECT descriptor FROM artifacts WHERE preparation_id=? ORDER BY id',(row['preparation_id'],)):
                descriptor=json.loads(item[0]);url=self.origin+PREFIX+'/'+code+'/artifacts/'+quote(descriptor['artifact_id'],safe='')+'?grant='+grant['id']
                result['artifacts'].append({**descriptor,**({'download_url':url,'download_url_expires_at':grant['expires']} if continuation is not None else {'url':url,'url_expires_at':grant['expires']})})
            if continuation is not None:result.update(import_grant_id=grant['id'],import_grant_expires_at=grant['expires']);result['share']['share_id']=row['id']
            return result

    def artifact(self,code,artifact_id,user_id,grant_id):
        with self.db() as db:
            row=self.available(code,user_id,db);grant=db.execute('SELECT * FROM grants WHERE id=? AND share_id=?',(uuid(grant_id),row['id'])).fetchone()
            if not grant or grant['revoked'] or grant['expires']<=self.now():raise ShareError('附件访问授权已失效',410,3212)
            item=db.execute('SELECT * FROM artifacts WHERE preparation_id=? AND id=?',(row['preparation_id'],ident(artifact_id))).fetchone()
            if not item:raise ShareError('分享附件不存在',404,3211)
            descriptor=json.loads(item['descriptor']);path=self.files/item['path']
            if not path.is_file() or path.stat().st_size!=descriptor['size_bytes']:raise ShareError('分享附件存储完整性异常',503,3217)
            return path,descriptor

    def managed(self,row):return {'share_id':row['id'],**self.record(row),'title':row['title'],'status':row['state'],'created_at':row['created'],**({'source_session_id':row['source_session_id']} if row['source_session_id'] else {}),'artifact_url_max_ttl_seconds':300}

    def listing(self,user_id,cursor=None,limit=20):
        if type(limit) is not int or not 1<=limit<=20:raise ShareError('分享分页参数无效')
        after=None
        if cursor:
            try:after=json.loads(base64.urlsafe_b64decode(cursor+'='*(-len(cursor)%4)))
            except (ValueError,TypeError):raise ShareError('分享分页游标无效') from None
            if not isinstance(after,list) or len(after)!=2 or type(after[0]) is not int or not isinstance(after[1],str):raise ShareError('分享分页游标无效')
        with self.db() as db:
            rows=db.execute("SELECT * FROM shares WHERE user_id=? AND state!='deleted'"+(' AND (created<? OR (created=? AND id<?))' if after else '')+' ORDER BY created DESC,id DESC LIMIT ?',[int(user_id),*([after[0],after[0],after[1]] if after else []),limit+1]).fetchall()
            result={'items':[self.managed(row) for row in rows[:limit]]}
            if len(rows)>limit:result['next_cursor']=base64.urlsafe_b64encode(json.dumps([rows[limit-1]['created'],rows[limit-1]['id']]).encode()).decode().rstrip('=')
            return result

    def mutate(self,user_id,share_id,op):
        files=[]
        with self.db() as db:
            row=db.execute('SELECT * FROM shares WHERE id=? AND user_id=?',(uuid(share_id),int(user_id))).fetchone()
            if not row:raise ShareError('分享记录不存在',404,3211)
            if row['state']=='deleted':
                if op=='delete':return None
                raise ShareError('分享记录已删除',404,3211)
            if op=='restore' and row['expires']<=self.now():raise ShareError('分享已过期，不能恢复',410,3212)
            state={'revoke':'revoked','restore':'active','delete':'deleted'}[op]
            if op!='restore':db.execute('UPDATE grants SET revoked=1 WHERE share_id=?',(row['id'],))
            db.execute('UPDATE shares SET state=? WHERE id=?',(state,row['id']))
            if op=='delete':
                files=[self.files/item[0] for item in db.execute('SELECT path FROM artifacts WHERE preparation_id=?',(row['preparation_id'],))]
                db.execute('DELETE FROM artifacts WHERE preparation_id=?',(row['preparation_id'],));db.execute("UPDATE shares SET payload='{}' WHERE id=?",(row['id'],))
            result=None if op=='delete' else self.managed(db.execute('SELECT * FROM shares WHERE id=?',(row['id'],)).fetchone())
        for path in files:path.unlink(missing_ok=True)
        return result

def register_harness_share_routes(app,gateway,origin=None,validator=validate_share):
    owner=ShareStore(Path(gateway.state)/'harness-shares',origin or os.getenv('DEEKSUCK_PUBLIC_ORIGIN','https://ai.iphone5.cn'),validator)
    public_root=harness_source_root()/'backend/natsum-core/public-share'
    @app.exception_handler(ShareError)
    async def error(request,value):return JSONResponse({'code':value.code,'msg':value.message},status_code=value.status,headers={'Cache-Control':'no-store'})
    async def member(request,required=True):
        try:_,user=await gateway.member(request);return int(user['id'])
        except CoreError as value:
            if value.status==401:
                if not required:return None
                raise ShareError('请先登录 DeekSuck',401,3201) from None
            raise
    async def body(request):
        chunks=[];size=0
        async for chunk in request.stream():
            size+=len(chunk)
            if size>POLICY['max_payload_bytes']:raise ShareError('分享载荷超出声明上限',413,3209)
            chunks.append(chunk)
        try:value=json.loads(b''.join(chunks))
        except (ValueError,UnicodeError):raise ShareError('分享请求格式无效') from None
        if not isinstance(value,dict):raise ShareError('分享请求格式无效')
        return value
    def envelope(value):return JSONResponse({'code':0,'msg':'','data':value},headers={'Cache-Control':'no-store'})

    @app.get('/share/{code}',include_in_schema=False)
    @app.get('/cn/share/{code}',include_in_schema=False)
    async def public_page(code:str):
        ident(code);path=public_root/'share-page.html'
        if not path.is_file():raise ShareError('公开分享页面尚未从源码构建',503,3217)
        return FileResponse(path,media_type='text/html',headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
    @app.get('/natsum-share-assets/{asset:path}',include_in_schema=False)
    async def public_asset(asset:str):
        candidate=(public_root/asset).resolve()
        if not asset or any(part.startswith('.') for part in Path(asset).parts) or not candidate.is_relative_to(public_root.resolve()) or not candidate.is_file() or candidate.suffix not in {'.js','.css','.svg','.png','.webp','.jpg','.woff','.woff2','.ttf'}:raise ShareError('分享页面资源不存在',404,3211)
        return FileResponse(candidate,headers={'X-Content-Type-Options':'nosniff','Cache-Control':'public,max-age=3600'})

    @app.get(PREFIX+'/capabilities')
    async def capabilities(request:Request):await member(request);return envelope(POLICY)
    @app.get(PREFIX+'/mine')
    async def listing(request:Request):
        user=await member(request)
        try:limit=int(request.query_params.get('limit',20))
        except ValueError:raise ShareError('分享分页参数无效') from None
        return envelope(await asyncio.to_thread(owner.listing,user,request.query_params.get('cursor'),limit))
    @app.post(PREFIX+'/preparations')
    async def prepare(request:Request):return envelope(await asyncio.to_thread(owner.prepare,await member(request),await body(request)))
    @app.post(PREFIX+'/preparations/{preparation_id}/artifacts')
    async def artifact(preparation_id:str,request:Request):
        user=await member(request);uuid(preparation_id);size=0
        async def receive():
            nonlocal size
            message=await request.receive()
            if message['type']=='http.request':
                size+=len(message.get('body',b''))
                if size>MAX_MULTIPART:raise ShareError('附件上传超过声明上限',413,3209)
            return message
        limited=Request(request.scope,receive)
        async with limited.form(max_files=1,max_fields=1,max_part_size=256*1024) as form:
            upload=form.get('file');raw=form.get('descriptor')
            if not isinstance(raw,str) or not hasattr(upload,'file') or set(form)!= {'descriptor','file'}:raise ShareError('附件上传格式无效')
            try:value=json.loads(raw)
            except ValueError:raise ShareError('附件描述格式无效') from None
            descriptor=await asyncio.to_thread(owner.validate_artifact,value)
            return envelope(await asyncio.to_thread(owner.store_artifact,preparation_id,user,descriptor,upload.file))
    @app.post(PREFIX+'/preparations/{preparation_id}/confirm')
    async def confirm(preparation_id:str,request:Request):return envelope(await asyncio.to_thread(owner.confirm,preparation_id,await member(request),await body(request)))
    @app.get(PREFIX+'/{code}/preview')
    async def preview(code:str,request:Request):return envelope(await asyncio.to_thread(owner.view,code,await member(request,False)))
    @app.post(PREFIX+'/{code}/continuation')
    async def continuation(code:str,request:Request):return envelope(await asyncio.to_thread(owner.view,code,await member(request,False),await body(request)))
    @app.get(PREFIX+'/{code}/artifacts/{artifact_id}')
    async def download(code:str,artifact_id:str,request:Request):
        path,descriptor=await asyncio.to_thread(owner.artifact,code,artifact_id,await member(request,False),request.query_params.get('grant'))
        image=descriptor['artifact_type']=='image';name=Path(descriptor['display_name'].replace('\\','/')).name
        return FileResponse(path,media_type=descriptor['mime_type'] if image else 'application/octet-stream',filename=name,content_disposition_type='inline' if image else 'attachment',headers={'Cache-Control':'no-store','X-Content-Type-Options':'nosniff','Content-Security-Policy':"sandbox; default-src 'none'"})
    @app.post(PREFIX+'/mine/{share_id}/revoke')
    async def revoke(share_id:str,request:Request):return envelope(await asyncio.to_thread(owner.mutate,await member(request),share_id,'revoke'))
    @app.post(PREFIX+'/mine/{share_id}/restore')
    async def restore(share_id:str,request:Request):return envelope(await asyncio.to_thread(owner.mutate,await member(request),share_id,'restore'))
    @app.delete(PREFIX+'/mine/{share_id}')
    async def delete(share_id:str,request:Request):return envelope(await asyncio.to_thread(owner.mutate,await member(request),share_id,'delete'))
    return owner
