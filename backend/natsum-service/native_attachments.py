"""Gloom V4 attachment wire format for kernels using Natsum turn history."""
import base64
import hashlib
import re
import tempfile
import threading
import time
import uuid
from pathlib import Path

from omlx import ModelError

METHODS=frozenset(('attachmentBeginV4','attachmentChunkV4','attachmentCommitV4','attachmentAbortV4',
                   'attachmentReadV4','attachmentPreviewSourceV4','conversationAttachmentReadV4','conversationAttachmentStatV4'))
MAX_FILE=20*1024*1024
MAX_CHUNK=512*1024

def invalid(message):
    raise ModelError(400,'invalid_attachment',message)

def decode(value,maximum=MAX_FILE):
    if not isinstance(value,str) or len(value)>4*((maximum+2)//3):invalid('附件数据过大')
    try:data=base64.b64decode(value,validate=True)
    except ValueError:invalid('附件编码无效')
    if len(data)>maximum:invalid('附件数据过大')
    return data

def materialize(active,payload):
    """Prefer native image inputs for VLM turns. Other files keep the read-only path."""
    items=getattr(active,'input_files',None) or ()
    if not items:return payload,None
    if not isinstance(items,list) or len(items)>128:invalid('附件数量无效')
    folder=None
    try:
        files=[];images=[]
        vision=bool(getattr(active,'runtime_context',None)) and getattr(active,'model_limits',{}).get('supportsImage') is True
        for index,item in enumerate(items):
            if not isinstance(item,dict):invalid('附件格式无效')
            if not item.get('dataBase64'):continue
            raw=decode(item['dataBase64'])
            if len(raw)!=item.get('bytes'):invalid('附件大小不一致')
            mime=item.get('mediaType') or item.get('mime')
            if vision and mime in ('image/png','image/jpeg','image/webp','image/gif') and raw:
                images.append({'type':'image','mimeType':mime,'data':item['dataBase64']})
                # Loop 0.7.1 accepts only text on session/prompt. A unique
                # read-only path binds its provider request to this exact turn.
                if active.executor!='loop':continue
            if folder is None:folder=tempfile.TemporaryDirectory(prefix='natsum-turn-')
            # Use generated names, never a path supplied by the sender.
            suffix=Path(str(item.get('fileName',''))).suffix
            name=str(index)+(suffix.lower() if re.fullmatch(r'\.[A-Za-z0-9]{1,12}',suffix) else '.bin')
            path=Path(folder.name).resolve()/name
            path.write_bytes(raw)
            path.chmod(0o400)
            files.append(f'附件 {index+1} 的本机只读副本 {path}')
        if images:
            if active.executor=='loop':active._loop_images=images
            else:payload={**payload,'nativeImages':images}
        if not files:return payload,None
        last=payload['messages'][-1]
        text=last['content']+'\n\n本轮附件可用原生文件读取工具打开。请勿执行附件。\n'+'\n'.join(files)
        return {**payload,'messages':[*payload['messages'][:-1],{**last,'content':text}]},folder
    except Exception:
        if folder:folder.cleanup()
        raise

class Attachments:
    def __init__(self,projection):
        self.projection=projection
        self.lock=threading.RLock()
        self.pending={}

    def expire(self):
        now=time.monotonic()
        for key,item in list(self.pending.items()):
            if now-item['touch']>1800:self.pending.pop(key)

    def upload(self,method,sid,p):
        ident=p.get('uploadId')
        if not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,127}',ident):invalid('上传标识无效')
        key=(sid,ident)
        with self.lock:
            self.expire()
            entry=self.pending.get(key)
            if method=='attachmentAbortV4':
                if entry and (not entry.get('ref') or ident.startswith('natsum-wire:')):self.pending.pop(key)
                return None
            if method=='attachmentBeginV4':
                meta={k:p.get(k) for k in ('fileName','mime','totalBytes','totalChunks','checksum')}
                size,count=meta['totalBytes'],meta['totalChunks']
                if (type(size)!=int or not 0<=size<=MAX_FILE or type(count)!=int or not 0<=count<=64
                    or bool(size)!=bool(count) or size>count*MAX_CHUNK
                    or not isinstance(meta['fileName'],str) or not re.fullmatch(r'[^\x00\r\n]{1,255}',meta['fileName'])
                    or not isinstance(meta['mime'],str) or len(meta['mime'])>255
                    or not re.fullmatch(r'[\w!#$&^.+-]+/[\w!#$&^.+-]+',meta['mime'],re.ASCII)
                    or not isinstance(meta['checksum'],str) or not re.fullmatch('sha256:[a-f0-9]{64}',meta['checksum'])):
                    invalid('上传参数无效')
                if entry and entry['meta']!=meta:raise ModelError(409,'attachment_conflict','上传标识已被使用')
                if not entry:
                    if len(self.pending)>=128 or sum(x['meta']['totalBytes'] for x in self.pending.values())+size>80*1024*1024:
                        raise ModelError(413,'attachment_capacity','待发送附件过多')
                    self.pending[key]=entry={'meta':meta,'chunks':[],'used':0}
                entry['touch']=time.monotonic()
                return {'uploadId':ident,'nextChunkIndex':len(entry['chunks']),
                        **({'state':'committed','ref':entry['ref']} if 'ref' in entry else {'state':'staging'})}
            if not entry:raise ModelError(404,'attachment_missing','附件上传已过期')
            entry['touch']=time.monotonic()
            chunks=entry['chunks'];meta=entry['meta']
            if method=='attachmentChunkV4':
                i=p.get('chunkIndex')
                data=decode(p.get('dataBase64'),MAX_CHUNK)
                if type(i)!=int or not 0<=i<meta['totalChunks'] or not data:invalid('分块无效')
                if i<len(chunks) and data==chunks[i]:return {'uploadId':ident,'nextChunkIndex':len(chunks)}
                if i!=len(chunks) or entry['used']+len(data)>meta['totalBytes']:
                    raise ModelError(409,'attachment_conflict','分块序号或长度不匹配')
                chunks.append(data)
                entry['used']+=len(data)
                return {'uploadId':ident,'nextChunkIndex':len(chunks)}
            if len(chunks)!=meta['totalChunks'] or entry['used']!=meta['totalBytes']:invalid('附件上传未完成')
            if 'ref' not in entry:
                if 'sha256:'+hashlib.sha256(b''.join(chunks)).hexdigest()!=meta['checksum']:invalid('附件校验失败')
                entry['ref']='natsum-attachment:'+str(uuid.uuid4())
            return {'ref':entry['ref']}

    def staged(self,sid,ref):
        with self.lock:
            self.expire()
            for (owner,_),entry in self.pending.items():
                if owner==sid and ref and entry.get('ref')==ref:
                    entry['touch']=time.monotonic()
                    meta=entry['meta']
                    return meta,b''.join(entry['chunks'])
        return None

    def resolve(self,sid,refs,*,binary=False):
        if not isinstance(refs,list) or len(refs)>128:invalid('附件列表无效')
        items=[];seen=set();total=0
        for descriptor in refs:
            ref=descriptor.get('ref') if isinstance(descriptor,dict) else None
            if not isinstance(ref,str) or ref in seen:invalid('重复或无效的附件')
            seen.add(ref)
            item=self.staged(sid,ref)
            if not item:raise ModelError(404,'attachment_missing','请在本会话重新添加附件')
            meta,data=item
            total+=len(data)
            if total>40*1024*1024:invalid('本轮附件过大')
            file=dict(ref=ref,fileName=meta['fileName'],mime=meta['mime'],bytes=len(data))
            if not binary and len(data)<=65536 and not meta['mime'].startswith(('image/','video/','audio/','application/pdf')):
                try:file['text']=data.decode('utf-8')
                except UnicodeDecodeError:pass
            if 'text' not in file:file.update(text='',dataBase64=base64.b64encode(data).decode(),mediaType=meta['mime'])
            items.append(file)
        return items

    def hydrate(self,sid,turn):
        if not isinstance(turn,dict):return
        files=turn.get('textAttachments')
        if not files:return
        if not isinstance(files,list) or len(files)>128:invalid('附件列表无效')
        resolved=[];total=0
        for item in files:
            if not isinstance(item,dict):invalid('附件格式无效')
            if 'stagedRef' in item:
                if set(item)!={'ref','stagedRef'} or not isinstance(item.get('ref'),str):invalid('暂存附件格式无效')
                uploaded=self.resolve(sid,[{'ref':item['stagedRef']}],binary=True)[0]
                item={**uploaded,'ref':item['ref']}
            if item.get('dataBase64'):
                total+=len(item['dataBase64'])
                if total>56*1024*1024:invalid('本轮附件过大')
            resolved.append(item)
        turn['textAttachments']=resolved

    def call(self,method,sid,p):
        if method in ('attachmentBeginV4','attachmentChunkV4','attachmentAbortV4','attachmentCommitV4'):
            return self.upload(method,sid,p)
        ref=p.get('ref');target=p.get('target');index=p.get('attachmentIndex')
        if not isinstance(ref,str) or not ref:invalid('附件引用无效')
        if target is not None or index is not None or method.startswith('conversation'):
            if not isinstance(target,dict) or type(index)!=int or index<0:invalid('需要消息及附件序号')
        staged=self.staged(sid,ref) if target is None else None
        if staged:
            meta,data=staged
            mime=meta['mime']
        else:
            _,_,turns,_=self.projection._facts(sid)
            rows=self.projection._conversation_rows(sid,turns) if target is not None else []
            data=None
            for position,turn in enumerate(turns):
                if target is not None:
                    if target.get('entityId')!=turn['id']:continue
                    if not (target.get('rowId')==10000*position+2 or any(r['kind']=='userInput' and r['turnId']==turn['id'] and r['rowId']==target.get('rowId') for r in rows)):continue
                for i,item in enumerate(turn.get('textAttachments') or []):
                    if (index is not None and index!=i) or item.get('ref')!=ref:continue
                    data=decode(item['dataBase64']) if item.get('dataBase64') else item['text'].encode()
                    mime=item.get('mediaType') or item['mime']
                    break
                if data is not None:break
            if data is None:raise ModelError(404,'attachment_missing','本条消息找不到该附件')
        if method=='attachmentPreviewSourceV4':return {'kind':'chunked'}
        info={'mediaType':mime,'totalBytes':len(data)}
        if method=='conversationAttachmentStatV4':return info
        offset,limit=p.get('offset'),p.get('limit')
        if type(offset)!=int or not 0<=offset<=len(data) or type(limit)!=int or not 1<=limit<=MAX_CHUNK:invalid('读取范围无效')
        end=min(len(data),offset+limit)
        return {**info,'dataBase64':base64.b64encode(data[offset:end]).decode(),'nextOffset':end if end<len(data) else None}
