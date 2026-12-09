"""Source-owned Natsum client publications, separate from private user content.

Admin APIs publish/revise/revoke documents and upload immutable hash-addressed
assets. Only assets referenced by an active publication are public. No campaign,
token, entitlement or user work is fabricated or imported at startup.
"""
import asyncio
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
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Request
from fastapi.responses import FileResponse
from .core import CoreError
from .harness_source import harness_source_root

KINDS={'configs','scenes','marketing'}
ASSET_PATH='/api/harness/client/assets/'
MAX_DOCUMENT=1024*1024
MAX_ASSET=16*1024*1024


def validate_publication(kind,value):
    """Reuse original client schemas, not a second Python business validator."""
    validator=harness_source_root()/'backend/natsum-core/client-content-validate.mjs'
    node=shutil.which('node')
    if not node or not validator.is_file():
        raise CoreError('原客户端发布校验器尚未构建',503,'client_validator_unavailable')
    try:
        result=subprocess.run([node,str(validator)],input=json.dumps({'kind':kind,'value':value}),text=True,
                              capture_output=True,timeout=10,check=False)
        response=json.loads(result.stdout)
    except (OSError,ValueError,subprocess.TimeoutExpired):
        raise CoreError('客户端发布校验器不可用',503,'client_validator_unavailable') from None
    if result.returncode or not response.get('valid'):
        raise CoreError('发布内容不符合原客户端合同',422,'invalid_client_publication')
    return response['value']


class ClientPublications:
    def __init__(self,root,origin,validator=validate_publication):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.assets=self.root/'assets';self.assets.mkdir(exist_ok=True,mode=0o700)
        parsed=urlsplit(origin)
        if parsed.scheme not in ('http','https') or not parsed.netloc or parsed.username or parsed.password or parsed.path not in ('','/') or parsed.query or parsed.fragment:
            raise ValueError('Invalid fixed publication origin')
        self.origin=origin.rstrip('/');self.validator=validator;self.lock=threading.RLock()
        self.path=self.root/'publications.sqlite3'
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS publications(kind TEXT PRIMARY KEY,revision INTEGER NOT NULL,payload TEXT,updated_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS assets(sha256 TEXT PRIMARY KEY,name TEXT NOT NULL,mime TEXT NOT NULL,size INTEGER NOT NULL,created_at REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS actions(user_id INTEGER NOT NULL,device_id TEXT NOT NULL,campaign_id TEXT NOT NULL,action_type TEXT NOT NULL,publication_revision INTEGER NOT NULL,created_at REAL NOT NULL,PRIMARY KEY(user_id,device_id,campaign_id,action_type,publication_revision));''')
            defaults=json.loads((Path(__file__).parent/'defaults/natsum-client-publication-v1.json').read_text())
            db.execute('INSERT OR IGNORE INTO publications VALUES(?,?,?,?)',('configs',1,json.dumps(defaults['configs']),time.time()))
        self.path.chmod(0o600)

    @contextmanager
    def db(self):
        with self.lock:
            db=sqlite3.connect(self.path);db.row_factory=sqlite3.Row
            try:
                with db:yield db
            finally:db.close()

    def get(self,kind):
        with self.db() as db:row=db.execute('SELECT * FROM publications WHERE kind=?',(kind,)).fetchone()
        if not row or row['payload'] is None:
            raise CoreError('该类客户端内容尚未发布或已撤销',404,'client_publication_not_found')
        return {'revision':row['revision'],'value':json.loads(row['payload'])}

    def referenced_assets(self,value):
        result=set()
        def walk(item):
            if isinstance(item,dict):
                if isinstance(item.get('src'),str) and isinstance(item.get('sha256'),str):
                    digest=item['sha256'];url=item['src']
                    if not re.fullmatch('[a-f0-9]{64}',digest) or url!=self.origin+ASSET_PATH+digest:
                        raise CoreError('发布资产必须属于本站受控哈希存储',422,'invalid_client_asset')
                    result.add(digest)
                for child in item.values():walk(child)
            elif isinstance(item,list):
                for child in item:walk(child)
            elif isinstance(item,str) and re.match(r'^https?://',item):
                parsed=urlsplit(item)
                if parsed.username or parsed.password or parsed.scheme+'://'+parsed.netloc!=self.origin:
                    raise CoreError('客户端发布链接只能指向本站来源',422,'client_origin_rejected')
        walk(value);return result

    def publish(self,kind,value,expected_revision=None):
        if kind not in KINDS:raise CoreError('发布类型不存在',404,'not_found')
        if expected_revision is not None and (type(expected_revision) is not int or expected_revision<0):raise CoreError('发布版本参数无效',422,'invalid_client_publication')
        raw=json.dumps(value,ensure_ascii=False)
        if len(raw.encode())>MAX_DOCUMENT:raise CoreError('发布内容过大',413,'client_publication_too_large')
        normalized=self.validator(kind,value)
        if normalized is not None:value=normalized
        raw=json.dumps(value,ensure_ascii=False)
        if kind=='marketing':
            def actions(item):
                if isinstance(item,dict):
                    if item.get('type')=='claim_gloom_plan':raise CoreError('本站没有原 Gloom 套餐领取业务',422,'client_entitlement_unavailable')
                    for child in item.values():actions(child)
                elif isinstance(item,list):
                    for child in item:actions(child)
            actions(value)
        refs=self.referenced_assets(value)
        with self.db() as db:
            row=db.execute('SELECT revision FROM publications WHERE kind=?',(kind,)).fetchone();current=row['revision'] if row else 0
            if expected_revision is not None and expected_revision!=current:raise CoreError('发布内容已被修改，请重新读取',409,'client_publication_conflict')
            for digest in refs:
                asset=db.execute('SELECT size FROM assets WHERE sha256=?',(digest,)).fetchone()
                if not asset or not (self.assets/digest).is_file():raise CoreError('发布引用的资产不存在',422,'client_asset_missing')
            revision=current+1
            db.execute('INSERT OR REPLACE INTO publications VALUES(?,?,?,?)',(kind,revision,raw,time.time()))
        return {'kind':kind,'revision':revision,'published':True}

    def revoke(self,kind,expected_revision=None):
        if kind not in KINDS:raise CoreError('发布类型不存在',404,'not_found')
        with self.db() as db:
            row=db.execute('SELECT revision FROM publications WHERE kind=?',(kind,)).fetchone();current=row['revision'] if row else 0
            if expected_revision is not None and expected_revision!=current:raise CoreError('发布内容已被修改',409,'client_publication_conflict')
            db.execute('INSERT OR REPLACE INTO publications VALUES(?,?,NULL,?)',(kind,current+1,time.time()))
        return {'kind':kind,'revision':current+1,'published':False}

    def store_asset(self,data,name):
        if not data or len(data)>MAX_ASSET:raise CoreError('资产为空或超出容量',413,'client_asset_size')
        name=Path(name.replace('\\','/')).name[:160]
        mime=('image/png' if data.startswith(b'\x89PNG\r\n\x1a\n') else 'image/jpeg' if data.startswith(b'\xff\xd8\xff') else
              'image/webp' if data.startswith(b'RIFF') and data[8:12]==b'WEBP' else 'video/mp4' if data[4:8]==b'ftyp' else
              'application/zip' if data.startswith(b'PK\x03\x04') else None)
        if not mime:raise CoreError('仅支持原客户端图片、MP4 或 ZIP 资产',422,'client_asset_type')
        if mime=='application/zip' and len(data)>8*1024*1024:raise CoreError('内容包超过原生 8MiB 上限',413,'client_asset_size')
        digest=hashlib.sha256(data).hexdigest();path=self.assets/digest
        with self.db() as db:
            if not path.exists():
                fd=os.open(path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
                with os.fdopen(fd,'wb') as stream:stream.write(data)
            if hashlib.sha256(path.read_bytes()).hexdigest()!=digest:raise CoreError('已有资产完整性异常',409,'client_asset_integrity')
            db.execute('INSERT OR IGNORE INTO assets VALUES(?,?,?,?,?)',(digest,name or digest,mime,len(data),time.time()))
        return {'src':self.origin+ASSET_PATH+digest,'sha256':digest,'sizeBytes':len(data),'mime':mime}

    def asset(self,digest,admin=False):
        if not re.fullmatch('[a-f0-9]{64}',digest):raise CoreError('资产不存在',404,'not_found')
        with self.db() as db:
            row=db.execute('SELECT * FROM assets WHERE sha256=?',(digest,)).fetchone()
            active=[json.loads(item['payload']) for item in db.execute('SELECT payload FROM publications WHERE payload IS NOT NULL')]
        if not row or (not admin and not any(digest in self.referenced_assets(value) for value in active)):
            raise CoreError('资产未公开发布',404,'client_asset_not_published')
        path=self.assets/digest
        if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=digest:
            raise CoreError('公开资产完整性校验失败',503,'client_asset_integrity')
        return path,dict(row)


def register_harness_client_routes(app,gateway,*,origin=None,validator=validate_publication):
    owner=ClientPublications(gateway.state/'harness-client',origin or os.getenv('DEEKSUCK_PUBLIC_ORIGIN','https://ai.iphone5.cn'),validator)
    @app.get('/api/harness/client/info')
    async def publication_info():
        # The transport can be loopback while published asset URLs use the
        # website's canonical origin. Clients must not guess or relax it.
        return {'origin':owner.origin}

    async def body(request):
        raw=await request.body()
        if len(raw)>MAX_DOCUMENT:raise CoreError('发布内容过大',413,'client_publication_too_large')
        try:value=json.loads(raw)
        except ValueError:raise CoreError('请求格式无效',422,'invalid_client_publication') from None
        if not isinstance(value,dict):raise CoreError('请求格式无效',422,'invalid_client_publication')
        return value

    @app.get('/api/harness/client/configs')
    @app.get('/api/v1/client/configs')
    async def configs(request:Request):return owner.get('configs')['value']

    @app.get('/api/harness/client/scenes')
    @app.get('/api/v1/client/scenes')
    async def scenes(request:Request):return owner.get('scenes')['value']

    @app.get('/api/harness/client/marketing/touch')
    @app.get('/api/v1/marketing/touch')
    async def marketing(request:Request):
        row=owner.get('marketing');value=row['value']
        language=request.headers.get('x-client-language',value['data']['language'])
        # One publication declares one actual locale; a missing locale is not
        # fabricated by relabeling content from a different language.
        if language!=value['data']['language']:raise CoreError('当前语言尚未发布投放',404,'client_publication_not_found')
        return {**value,'data':{**value['data'],'server_time':int(time.time())}}

    @app.post('/api/harness/client/marketing/touch/action')
    @app.post('/api/v1/marketing/touch/action')
    async def action(request:Request):
        _session,user=await gateway.member(request);data=await body(request)
        row=owner.get('marketing');campaign=data.get('campaign_id');action_type=data.get('action_type')
        try:device=str(UUID(request.headers.get('x-device-mid','')))
        except ValueError:raise CoreError('设备标识无效',422,'invalid_client_device') from None
        if action_type not in ('confirm','cancel') or not any(item.get('campaign_id')==campaign for item in row['value']['data']['deliveries']):
            raise CoreError('投放不存在或操作无效',409,'client_campaign_unavailable')
        with owner.db() as db:db.execute('INSERT OR IGNORE INTO actions VALUES(?,?,?,?,?,?)',(int(user['id']),device,campaign,action_type,row['revision'],time.time()))
        return {'code':0}

    @app.get('/api/harness/client/assets/{digest}')
    async def asset(digest:str):
        path,row=owner.asset(digest)
        # Revalidate publication on each fetch, including after revocation.
        return FileResponse(path,media_type=row['mime'],headers={'Cache-Control':'no-store','ETag':'"'+digest+'"','X-Content-Type-Options':'nosniff','Content-Security-Policy':"default-src 'none'; sandbox"})

    @app.get('/api/admin/harness/client/publications')
    async def publications(request:Request):
        await gateway.member(request,admin=True)
        with owner.db() as db:return {'items':[{'kind':row['kind'],'revision':row['revision'],'published':row['payload'] is not None,'value':json.loads(row['payload']) if row['payload'] else None} for row in db.execute('SELECT * FROM publications ORDER BY kind')]}

    @app.put('/api/admin/harness/client/publications/{kind}')
    async def publish(kind:str,request:Request):
        await gateway.member(request,admin=True);data=await body(request)
        if 'value' not in data:raise CoreError('缺少发布内容',422,'invalid_client_publication')
        return await asyncio.to_thread(owner.publish,kind,data['value'],data.get('expectedRevision'))

    @app.delete('/api/admin/harness/client/publications/{kind}')
    async def revoke(kind:str,request:Request):
        await gateway.member(request,admin=True)
        expected=request.query_params.get('expectedRevision')
        if expected is not None and not expected.isdigit():raise CoreError('版本参数无效',422,'invalid_client_publication')
        return owner.revoke(kind,int(expected) if expected is not None else None)

    @app.post('/api/admin/harness/client/assets')
    async def upload(request:Request):
        await gateway.member(request,admin=True);parts=[];size=0
        async for chunk in request.stream():
            size+=len(chunk)
            if size>MAX_ASSET:raise CoreError('资产超出容量',413,'client_asset_size')
            parts.append(chunk)
        return await asyncio.to_thread(owner.store_asset,b''.join(parts),request.query_params.get('name','asset'))

    return owner
