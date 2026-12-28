"""Federate the existing desktop search, open public evidence and preserve provenance."""
from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import Message
import hashlib
import html
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import threading
import time
import zlib
from urllib.parse import parse_qsl, quote, unquote, urlencode, urljoin, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

from host_platform import node_executable
from .documents import CHAPTER, MAX_BYTES, clean, parse
from .chapter import label_id
from .neural import gateway
from .retrieval import normal, query_terms, terms

AGENT='NatsumResearch/1.0 (+https://github.com/Natsummerance/Natsum)'
SECRET=re.compile(r'\bBearer\s+\S+|\bsk-[\w-]{10,}|\beyJ[\w-]{12,}\.[\w-]+\.[\w-]+|\b[\w.+-]+@[\w.-]+\.\w+|://[^\s/]+@|(?:api[_-]?key|passwd|authorization|access_token|cookie|password|token)\s*[:=]|(?:^|\s)/(?:Users|etc|private|home|Volumes)/|[a-z]:[\\/]Users[\\/]|(?:localhost|127\.0\.0\.1|169\.254\.169\.254)(?::\d+|/)',re.I)
PRIVATE=re.compile(r'(?i)\b[\w.-]+\.(?:onion|intranet|local|localdomain|localhost|internal|corp|lan|home|private)\b|\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254|127\.\d{1,3})\.\d{1,3}\.\d{1,3}\b')
LOCAL=re.compile(r'^(?:本地文档|local-docs)\s*[:：]',re.I)
NOVEL=re.compile(r'小说|章回|第.{1,8}[回章]|原文|全文|公版|名著|维基文库|小说集|\b(?:novel|fiction|wikisource|chapter|public domain)\b',re.I)
BLOCKED=re.compile(r'^(?:(?:请先|立即|需要|账号)?登录(?:后|验证|会员)|验证码|安全验证|访问受限|just a moment|log in to|sign in to|captcha|access denied|verify you are human|robot check)',re.I)
ERRORS=(OSError,ValueError,TypeError,UnicodeError,http.client.HTTPException,TimeoutError,subprocess.SubprocessError)
MIMES={'application/pdf':'pdf','application/epub+zip':'epub',
       'application/vnd.openxmlformats-officedocument.wordprocessingml.document':'docx',
       'application/vnd.openxmlformats-officedocument.presentationml.presentation':'pptx',
       'text/html':'html','application/xhtml+xml':'xhtml','application/json':'json','application/vnd.github+json':'json',
       'application/atom+xml':'xml','application/rss+xml':'xml','application/ld+json':'json','application/x-ndjson':'jsonl',
       'text/plain':'txt','text/markdown':'md','text/csv':'csv','application/xml':'xml','text/xml':'xml'}


def public_query(query):
    if not isinstance(query,str):raise ValueError('搜索词无效')
    query=normal(query).strip() if LOCAL.match(query) else query.strip()
    check=normal(unquote(unquote(normal(query))))
    if not LOCAL.match(query) and PRIVATE.search(check):
        raise ValueError('内网和洋葱网络请使用专用检索入口')
    if not 1<=len(query)<=500 or re.search(r'[\0-\x1f\x7f]',query) or SECRET.search(check):
        raise ValueError('请使用不含凭据或本机路径的简短公开关键词')
    return query


def public_host(host):
    if not isinstance(host,str):raise ValueError('域名无效')
    host=host.lower().rstrip('.').encode('idna').decode()
    if (not re.fullmatch(r'[a-z0-9.-]{1,253}',host) or '.' not in host or '..' in host
            or host.endswith(('.internal','.local','.localdomain','.localhost','.lan','.home','.onion','.intranet','.corp','.private'))
            or host=='localhost'):
        raise ValueError('仅支持公开域名')
    return host


def permitted(host,sites):
    return not sites or any(host==s or host.endswith('.'+s) for s in sites)


def canonical(url,sites=()):
    if (not isinstance(url,str) or not url or len(url)>4096 or
            re.search(r'[\x00-\x20\\\x7f]',url) or SECRET.search(unquote(url))):
        raise ValueError('只支持不含凭据的公开网址')
    p=urlsplit(url)
    if p.scheme not in ('http','https') or p.username is not None or p.password is not None:
        raise ValueError('仅支持公开 HTTP(S) 来源')
    host=public_host(p.hostname)
    if p.port is not None and p.port!=(443 if p.scheme=='https' else 80):
        raise ValueError('不接受自定义网页端口')
    if not permitted(host,sites):raise ValueError('网页不在指定站点范围内')
    query='&'.join(item for item in p.query.split('&') if item and
                   not item.lower().startswith(('utm_','spm=','fbclid=','gclid=')))
    return urlunsplit((p.scheme,host,quote(p.path or '/',safe="/%:@!$&'()*+,;=-._~"),
                       quote(query,safe="&=+@:/%?!'()*,-._~;"),''))


def direct(host,port,timeout):
    # DNS is resolved once for this hop. Connect only to the checked address
    # while TLS and Host still identify the original domain.
    from .dns import addresses
    records=addresses(host,port,timeout)
    if not records:raise OSError('找不到公开地址')
    for _,_,_,_,addr in records:
        ip=ipaddress.ip_address(addr[0])
        if (not ip.is_global or ip.is_multicast or ip.is_unspecified or ip.is_reserved or
                ip.version==6 and (ip.ipv4_mapped or ip not in ipaddress.ip_network('2000::/3') or
                                   ip.sixtofour or ip.teredo)):
            raise ValueError('禁止访问非公网地址')
    deadline=time.monotonic()+timeout
    for family,kind,protocol,_,addr in records[:6]:
        stream=socket.socket(family,kind,protocol)
        try:
            stream.settimeout(max(.1,min(5,deadline-time.monotonic())))
            stream.connect(addr)
            stream.settimeout(max(.1,deadline-time.monotonic()))
            return stream
        except OSError:
            stream.close()
            if time.monotonic()>=deadline:break
    raise OSError('公开站点未连接')


@dataclass
class Page:
    url:str
    data:bytes
    kind:str
    encoding:str
    when:str
    modified:str


def decompress_body(data,encoding,limit):
    try:
        inflater=zlib.decompressobj(zlib.MAX_WBITS if encoding=='deflate' else 16+zlib.MAX_WBITS)
        body=inflater.decompress(data,limit+1)
        if len(body)>limit or not inflater.eof or inflater.unused_data:raise ValueError('来源过大或压缩数据不完整')
        return body
    except zlib.error as error:raise ValueError('来源压缩格式无效') from error


def fetch(url,*,sites=(),limit=MAX_BYTES,timeout=22,cancel=None,check=None,redirect=True,transport=None,inventory=False):
    end=time.monotonic()+timeout
    for _ in range(6):
        if cancel and cancel():raise InterruptedError('已取消')
        url=canonical(url,sites) if transport is None else transport.validate(url)
        if check:check(url)
        p=urlsplit(url)
        remaining=end-time.monotonic()
        if remaining<=0:raise TimeoutError('来源访问超时')
        conn=(http.client.HTTPSConnection if p.scheme=='https' else http.client.HTTPConnection)(
            p.hostname,timeout=remaining)
        connect=direct if transport is None else transport.connect
        conn._create_connection=lambda addr,t,*_:connect(addr[0],addr[1],t)
        try:
            conn.request('GET',p.path+('?'+p.query if p.query else ''),headers={
              'User-Agent':AGENT,'Accept-Encoding':'identity','Accept':'text/html,text/plain,application/json,application/pdf,application/epub+zip,*/*;q=0.6'})
            res=conn.getresponse()
            if res.status in (301,302,303,307,308) and redirect and res.getheader('location'):
                location=urljoin(url,res.getheader('location'))
                if p.scheme=='https' and urlsplit(location).scheme!='https':raise ValueError('拒绝降级跳转')
                url=location
                continue
            if res.status!=200:raise ValueError('HTTP '+str(res.status))
            encoding=res.getheader('Content-Encoding','identity').lower().strip()
            if (encoding not in ('identity','','gzip','x-gzip','deflate') or
                    int(res.getheader('Content-Length','0'))>limit):
                raise ValueError('来源过大或编码不受支持')
            info=Message()
            info['content-type']=res.getheader('Content-Type','text/plain')
            kind=MIMES.get(info.get_content_type())
            if not kind and info.get_content_type().endswith('+json'):kind='json'
            if not kind and info.get_content_type()=='application/octet-stream':
                ext=Path(p.path).suffix.lower().lstrip('.')
                if ext in ('txt','epub','pdf','md','docx','pptx'):kind=ext
            if inventory and p.path.endswith('/objects.inv'):kind='inv'
            if not kind:raise ValueError('非文档类型')
            body=bytearray()
            while True:
                if cancel and cancel():raise InterruptedError('已取消')
                if time.monotonic()>=end:raise TimeoutError('读取原文超时')
                piece=res.read1(min(65536,limit+1-len(body)))
                if not piece:break
                body.extend(piece)
                if len(body)>limit:raise ValueError('来源超出大小上限')
            if res.length is not None and res.length>0:raise ValueError('原文未下载完整')
            if encoding in ('gzip','x-gzip','deflate'):
                body=decompress_body(body,encoding,limit)
            if not body:raise ValueError('来源无正文')
            return Page(url,bytes(body),kind,info.get_content_charset() or '',
                        datetime.now(timezone.utc).isoformat(timespec='seconds'),res.getheader('Last-Modified','')[:140])
        finally:conn.close()
    raise ValueError('来源跳转次数过多')


class Crawl:
    """One domain policy cache per explicit collection, with bounded pacing."""
    def __init__(self,cancel):
        self.cancel=cancel
        self.rules={}
        self.last={}
        self.lock=threading.Lock()
        self.gates={}

    def check(self,url):
        p=urlsplit(url)
        origin=p.scheme+'://'+p.netloc
        with self.lock:
            gate=self.gates.setdefault(origin,threading.Lock())
        with gate:
            if self.cancel():raise InterruptedError('已取消')
            if origin not in self.rules:
                rules=RobotFileParser()
                try:
                    res=fetch(origin+'/robots.txt',sites=[p.hostname],limit=512*1024,
                              timeout=7,cancel=self.cancel)
                    rules.parse(res.data.decode('utf-8','replace').splitlines())
                except ValueError as error:
                    if str(error) not in ('HTTP 404','HTTP 410'):raise
                    rules.parse([])
                self.rules[origin]=rules
            policy=self.rules[origin]
            if not policy.can_fetch('NatsumResearch',url):raise ValueError('站点不允许采集该页面')
            delay=max(1,policy.crawl_delay('NatsumResearch') or 1)
            if delay>45:raise ValueError('来源需要较长采集间隔，请稍后单独导入')
            while self.last.get(origin,0)+delay>time.monotonic():
                if self.cancel():raise InterruptedError('已取消')
                time.sleep(.1)
            self.last[origin]=time.monotonic()


def page_document(page,label=''):
    name=unquote(urlsplit(page.url).path).rstrip('/').split('/')[-1] or urlsplit(page.url).hostname
    doc=parse(page.data,name,kind=page.kind,url=page.url,encoding=page.encoding,title=label)
    snippet=doc.segments[0].body[:200]
    if BLOCKED.search(doc.title) or BLOCKED.search(snippet) or re.search(
            r'(登录后阅读|付费后继续|订阅后查看|购买本章|本章为VIP|captcha-delivery|cf-chl-)',snippet,re.I):
        raise ValueError('该来源需要登录、付费或验证')
    return doc


def gateway_search(query,limit=8,mode='auto'):
    """The relay exposes exactly one operation. Never forward arbitrary gateway messages."""
    q=public_query(query)
    if type(limit)!=int or not 1<=limit<=12 or mode not in ('deep','standard','auto','quick'):
        raise ValueError('联网参数无效')
    try:
        value=gateway({'op':'search','q':q,'limit':limit,'mode':mode,'scope':'desktop'})
    except (ValueError,OSError):
        if LOCAL.match(q):raise ValueError('本地目录不可用，未联网')
        return {}
    if value.get('blocked'):raise ValueError('搜索词包含受保护信息')
    return value


def portable(query,limit):
    if LOCAL.match(query):return []
    script=Path(__file__).with_name('public-search.mjs')
    result=subprocess.run([node_executable(),str(script)],
        input=json.dumps({'query':query,'limit':limit}).encode(),stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
        cwd=script.parent,env={'NATSUM_SKIP_GATEWAY':'1',**{k:os.environ[k] for k in ('SYSTEMROOT','WINDIR','PATH','LANG','TMPDIR','TEMP','TMP')
                                if k in os.environ}},timeout=24)
    if result.returncode!=0:raise ValueError('公开搜索暂不可用')
    value=json.loads(result.stdout)
    return value['sources']


def work_title(query):
    titles=re.findall('《([^》]{1,100})》',query)
    if titles:return titles[0]
    key=re.sub(r'(?i)\b(project gutenberg|wikisource|novel|ebook|public domain|gutenberg|fiction)\b|\bsite:\S+','',query)
    return key.strip(' "“”') or query


def wiki(query,limit,sites,cancel):
    lang='zh' if re.search('[\u3400-\u9fff]',query) else 'en'
    domain=lang+'.wikisource.org'
    if not permitted(domain,sites):return []
    key=work_title(query)
    url='https://'+domain+'/w/api.php?'+urlencode(dict(action='query',list='search',
          srsearch=key,srnamespace=0,srlimit=limit,format='json',utf8=1))
    response=fetch(url,timeout=10,limit=2*1024**2,cancel=cancel)
    rows=json.loads(response.data).get('query',{}).get('search',[])
    return [{'title':item['title'],'url':'https://'+domain+'/wiki/'+quote(item['title'].replace(' ','_')),
             'snippet':html.unescape(re.sub('<[^>]+>','',item.get('snippet','')))[:400],
             'evidence':'record','source':'wikisource'} for item in rows]


def sites_for(query,sites):
    if sites is not None and (not isinstance(sites,list) or len(sites)>8):raise ValueError('最多限制八个站点')
    targets=[public_host(s) for s in sites or []]
    included=[public_host(name) for name in re.findall(r'(?:^|\s)site:([\w.-]+)',query,re.I)]
    excluded=[public_host(name) for name in re.findall(r'(?:^|\s)-site:([\w.-]+)',query,re.I)]
    if included and targets:
        scope=[d for d in included if permitted(d,targets)]+[d for d in targets if permitted(d,included)]
        if not scope:raise ValueError('检索站点与指定范围没有交集')
        targets=scope
    return list(dict.fromkeys(targets or included)),excluded


def search_channels(query,limit,mode='auto',cancel=lambda:False):
    response=gateway_search(query,limit,mode)
    if response.get('results') or LOCAL.match(query) or cancel():return response
    from .channels import search
    rows=search(query,limit,mode,cancel)
    return {'results':rows,'mode':mode,'cache':False,'portable':True,'untrusted':True}


def lookup(query,limit,deep=True,cancel=lambda:False):
    return search_channels(query,limit,'deep' if deep else 'auto',cancel).get('results') or []


def discover(query,*,questions=None,sites=None,limit=8,cancel=lambda:False):
    """Reciprocal ranks with source diversity and hard site constraints on every hop."""
    query=public_query(query)
    if LOCAL.match(query):raise ValueError('本地文档仅供离线查询，不能作为公网关键词')
    scope,excluded=sites_for(query,sites)
    if (type(limit)!=int or not 1<=limit<=20 or
            questions is not None and (not isinstance(questions,list) or len(questions)>4)):
        raise ValueError('一次最多四个子问题，返回 1–20 个来源')
    queries=[query]
    for q in questions or []:
        q=public_query(q)
        if LOCAL.match(q):raise ValueError('不能将本地文档搜索转为联网查询')
        if normal(q) not in set(map(normal,queries)):queries.append(q)
    if len(queries)==1:
        pieces=[p.strip() for p in re.split(r'[；;\n]|(?<=[?？])\s*',query) if len(p.strip())>=4]
        if len(pieces)>1:queries+=pieces[:3]
    jobs=[]
    from .neural import gateway_path
    if gateway_path() and (NOVEL.search(query) or any(s.endswith('wikisource.org') for s in scope)):
        jobs.append((wiki,(query,min(10,limit),scope,cancel)))
    for i,q in enumerate(queries):
        qscope=scope if scope and not re.search(r'\bsite:',q,re.I) else []
        for domain in qscope[:4] or ['']:
            qsite=q+' site:'+domain if domain else q
            if len(qsite)>500:raise ValueError('检索词连同站点限制不能超过 500 字')
            jobs.append((lookup,(qsite,min(12,limit+3),i==0,cancel)))
    results={}
    rank=Counter()
    errors=[]
    words=set(query_terms(query))
    work=work_title(query) if NOVEL.search(query) or '《' in query else ''
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(f,*args) for f,args in jobs[:9]]
        for index,future in enumerate(futures):
            if cancel():raise InterruptedError('已取消')
            try:
                rows=future.result()
            except ERRORS:
                errors.append('搜索通道暂不可用')
                continue
            dedup=set()
            for pos,item in enumerate(rows):
                try:url=canonical(item.get('url'),scope)
                except (ValueError,TypeError,AttributeError):continue
                host=urlsplit(url).hostname
                if url in dedup or excluded and permitted(host,excluded):continue
                dedup.add(url)
                title=clean(str(item.get('title') or unquote(urlsplit(url).path)))[:180]
                snippet=clean(str(item.get('snippet') or ''))[:680]
                if BLOCKED.match(title):continue
                rank[url]+=20/(20+pos)*(1 if not index else .86)
                record={'title':title,'url':url,'snippet':snippet,'evidence':item.get('evidence') or 'snippet',
                        'channel':item.get('source') or 'web'}
                if item.get('publishedAt'):record['publishedAt']=str(item['publishedAt'])[:60]
                if url not in results or record['evidence']=='passage':results[url]=record
    for url,row in results.items():
        match=len(words & set(terms(row['title']+' '+row['snippet'])))/max(1,len(words))
        rank[url]+=.55*match+.13*(row['evidence']=='passage')
        if row['channel']=='wikisource':rank[url]+=.3
        if work and normal(row['title']).startswith(normal(work)):rank[url]+=1.1
    selected=[]
    domains=Counter()
    while len(selected)<limit and rank:
        key=max(rank,key=lambda u:rank[u]-.22*domains[urlsplit(u).hostname])
        rank.pop(key)
        selected.append(results[key])
        domains[urlsplit(key).hostname]+=1
    if not selected and len(errors)==len(futures):
        raise ValueError('公开搜索暂不可用，请稍后重试')
    return selected


def best_excerpt(doc,words):
    best=(float('-inf'),None)
    freq=Counter()
    rows=[]
    for p in doc.segments:
        overlap=words & set(terms(p.body+' '+p.heading))
        freq.update(overlap)
        rows.append((p,overlap))
    for p,overlap in rows:
        score=sum(1/(1+freq[w]/len(rows)) for w in overlap)
        score/=max(1,len(words))
        if score>best[0]:best=score,p
    return best


def chapters(doc,url,first,last):
    if any(type(n)!=int for n in (first,last)) or first<1 or last<first or last-first>=300:
        raise ValueError('章节范围无效，每次最多 300 章')
    host=urlsplit(url).hostname
    numbered=defaultdict(dict)
    bare=defaultdict(dict)
    for label,link in doc.links:
        found=label_id(label)
        if not found:continue
        explicit,key=found
        try:link=canonical(urljoin(url,link),[host])
        except ValueError:continue
        if urlsplit(link).hostname!=host or link==url:continue
        (numbered if explicit else bare)[key].setdefault(link,label)
    entries=numbered or bare
    if not entries:raise ValueError('未识别章节编号，请提供带章号的目录')
    selected=[]
    for number in range(first,last+1):
        matches=entries.get(number)
        if not matches:raise ValueError(f'目录缺少第 {number} 章，请检查范围或提供该章链接')
        if len(matches)>1:raise ValueError(f'第 {number} 章有多个链接，请提供单卷目录或指定链接')
        selected.append(next(iter(matches.items())))
    if len({url for url,_ in selected})!=len(selected):
        raise ValueError('多个章节共用同一个网页，请直接导入该页')
    return selected


def is_index(doc):
    # Reject lists of links, captcha pages and navigation shells as evidence.
    linked=sum(len(t) for t,_ in doc.links)
    text=sum(len(p.body) for p in doc.segments)
    return (text<65 or len(doc.links)>=8 and linked>text*.7 or
            len(doc.links)>=18 and sum(bool(CHAPTER.match(t)) for t,_ in doc.links)>=8 and text<4000)


def open_candidate(item,sites,words,cancel,crawl):
    page=fetch(item['url'],sites=sites,limit=12*1024**2,timeout=17,cancel=cancel,check=crawl.check)
    doc=page_document(page)
    if is_index(doc):
        return {'type':'index','url':page.url,'title':doc.title,
                'chapters':sum(bool(CHAPTER.match(t)) for t,_ in doc.links)},None
    score,p=best_excerpt(doc,words)
    return {'type':'passage','title':doc.title or item['title'],'url':page.url,'excerpt':p.body,
            'section':p.heading,'page':p.page,'retrievedAt':page.when,'lexical':round(score,4)},(page,doc)


def research(query,*,questions=None,sites=None,limit=5,encoder=None,cancel=lambda:False,crawl=None):
    if type(limit)!=int or not 1<=limit<=10:raise ValueError('深度检索支持 1–10 个来源')
    scope,excluded=sites_for(query,sites)
    pool=discover(query,questions=questions,sites=scope,limit=min(16,limit*2+2),cancel=cancel)
    if cancel():raise InterruptedError('已取消')
    crawl=crawl or Crawl(cancel)
    words=set(query_terms(query))
    opened=[]
    documents={}
    rejected=[]
    seen=set()
    # Expand the search only if the first frontier lacked enough real sources.
    for stage in (pool[:limit+2],pool[limit+2:]):
        if len(documents)>=limit:break
        with ThreadPoolExecutor(max_workers=4) as ex:
            tasks=[(item,ex.submit(open_candidate,item,scope,words,cancel,crawl)) for item in stage]
            for item,future in tasks:
                if cancel():raise InterruptedError('已取消')
                try:row,data=future.result()
                except ERRORS as err:
                    rejected.append({'url':item['url'],'reason':str(err)[:100] if isinstance(err,ValueError) else '无法打开原文'})
                    continue
                host=urlsplit(row['url']).hostname
                if excluded and permitted(host,excluded):continue
                if data:
                    fingerprint=hashlib.sha256(normal(row['excerpt']).encode()).digest()
                    if fingerprint in seen or row['url'] in documents:continue
                    seen.add(fingerprint)
                    documents[row['url']]=data
                opened.append(row)
    passages=[r for r in opened if r['type']=='passage']
    calibrated=False
    if encoder and encoder.name and passages:
        try:
            docs=[r['title']+'\n'+r['excerpt'] for r in passages[:12]]
            values=encoder.rerank(query,docs)
            calibrated=values is not None
            if values is None:
                q=encoder.query(query)
                values=[sum(x*y for x,y in zip(q,vec)) for vec in encoder.embed(docs)]
            for row,value in zip(passages,values):row['relevance']=round(value,5)
        except (ValueError,OSError):pass
    passages.sort(key=lambda x:-(x.get('relevance',0)+.55*x['lexical']))
    leads=[]
    accepted=[]
    peak=max((r.get('relevance',0) for r in passages),default=0)
    for row in passages:
        # A domain index, weak semantic match or zero-overlap hit may still
        # be useful for discovery. Never silently file it as source material.
        score=row.get('relevance')
        weak=(row['lexical']<=0 and (score is None or score<(.055 if calibrated else .83)))
        if calibrated and score is not None and row['lexical']<.25:
            weak=weak or score<min(.09,.1*peak)
        if weak:leads.append({k:row[k] for k in ('url','title')})
        elif len(accepted)<limit:accepted.append(row)
    results={'untrusted':True,'items':accepted,'leads':leads[:6],'directories':[r for r in opened if r['type']=='index'][:4],
             'unavailable':rejected[:6],'candidates':len(pool)}
    # Never store a search snippet or a failed page.
    return results,[documents[r['url']] for r in accepted]
