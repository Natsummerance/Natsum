"""Federate the existing desktop search, open public evidence and preserve provenance."""
from __future__ import annotations

from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import Message
from email.utils import parsedate_to_datetime
import html
import http.client
import ipaddress
import json
import math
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
from host_process import child_environment
from . import identity, publications, web_evidence
from .publications import work_title
from .documents import BLOCKED, blocked_notice, CHAPTER, MAX_BYTES, clean, html_codecs, parse
from .chapter import label_id
from .neural import gateway
from .retrieval import CJK, HEADING_FOLD, normal

AGENT='NatsumResearch/1.0 (+https://github.com/Natsummerance/Natsum)'
ANONYMOUS_SEARCH='https://api.anysearch.com/v1/search'
CHINANEWS_SEARCH='https://sou.chinanews.com.cn/search/news'
MAX_QUESTIONS=6
MAX_READINGS=12
SECRET=re.compile(r'\bBearer\s+\S+|\bsk-[\w-]{10,}|\beyJ[\w-]{12,}\.[\w-]+\.[\w-]+|\b[\w.+-]+@[\w.-]+\.\w+|://[^\s/]+@|(?:api[_-]?key|passwd|authorization|access_token|cookie|password|token)\s*[:=]|\bfile://|(?:^|[\s"\x27(])/(?:Users|etc|private|home|Volumes)/|[a-z]:[\\/]Users[\\/]|(?:localhost|127\.0\.0\.1|169\.254\.169\.254)(?::\d+|/)',re.I)
PRIVATE=re.compile(r'(?i)\b[\w.-]+\.(?:onion|intranet|local|localdomain|localhost|internal|corp|lan|home|private)\b|\b(?:10\.\d{1,3}|192\.168|172\.(?:1[6-9]|2\d|3[01])|169\.254|127\.\d{1,3})\.\d{1,3}\.\d{1,3}\b')
LOCAL=re.compile(r'^(?:本地文档|local-docs)\s*[:：]',re.I)
NOVEL=re.compile(r'小说|章回|第.{1,8}[回章]|原文|全文|公版|名著|维基文库|小说集|\b(?:novel|fiction|wikisource|chapter|public domain)\b',re.I)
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


class SearchBackoff(ValueError):
    """The public keyword service can send a delay or an HTTP date."""
    def __init__(self,res):
        super().__init__('HTTP '+str(res.status))
        value=res.getheader('Retry-After','')
        self.seconds=180
        try:
            delay=int(value) if value.isdecimal() else parsedate_to_datetime(value).timestamp()-time.time()
            self.seconds=max(self.seconds,delay)
        except (ValueError,TypeError,OverflowError,OSError):
            pass


def decompress_body(data,encoding,limit):
    try:
        inflater=zlib.decompressobj(zlib.MAX_WBITS if encoding=='deflate' else 16+zlib.MAX_WBITS)
        body=inflater.decompress(data,limit+1)
        if len(body)>limit or not inflater.eof or inflater.unused_data:raise ValueError('来源过大或压缩数据不完整')
        return body
    except zlib.error as error:raise ValueError('来源压缩格式无效') from error


def fetch(url,*,sites=(),limit=MAX_BYTES,timeout=22,cancel=None,check=None,redirect=True,transport=None,inventory=False,
          search_term=None):
    body=None
    headers={'User-Agent':AGENT,'Accept-Encoding':'identity',
             'Accept':'text/html,text/plain,application/json,application/pdf,application/epub+zip,*/*;q=0.6'}
    if search_term is not None:
        # Public search forms only. No credential lookup, arbitrary payload,
        # proxy or redirect.
        q=public_query(search_term)
        if url not in (ANONYMOUS_SEARCH,CHINANEWS_SEARCH) or transport is not None or LOCAL.match(q):
            raise ValueError('仅允许匿名查询公开搜索词')
        redirect=False
        if url==CHINANEWS_SEARCH:
            headers.update({'Content-Type':'application/x-www-form-urlencoded','Accept':'text/html'})
            body=urlencode({'q':q}).encode()
        else:
            headers.update({'Content-Type':'application/json','Accept':'application/json'})
            body=json.dumps({'query':q,'max_results':10},ensure_ascii=False).encode()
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
            conn.request('GET' if body is None else 'POST',p.path+('?'+p.query if p.query else ''),
                         body=body,headers=headers)
            res=conn.getresponse()
            if search_term is not None and res.status in (429,503):raise SearchBackoff(res)
            if res.status in (301,302,303,307,308) and redirect and res.getheader('location'):
                location=urljoin(url,res.getheader('location'))
                target=urlsplit(location)
                if p.scheme=='https' and target.scheme!='https':
                    # Older permalinks sometimes publish an http: canonical
                    # path on the very same host. Only try it over TLS.
                    if transport or target.scheme!='http' or target.netloc!=p.netloc:
                        raise ValueError('拒绝降级跳转')
                    location=target._replace(scheme='https').geturl()
                    if canonical(location,sites)==url:raise ValueError('拒绝降级跳转')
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
    """Cache robots per collection. Share explicit delays across concurrent turns."""
    _schedule_lock=threading.Lock()
    _next={}
    def __init__(self,cancel,*,excluded=()):
        self.cancel=cancel
        self.excluded=tuple(excluded)
        self.rules={}
        self.last={}
        self.lock=threading.Lock()
        self.gates={}

    def check(self,url):
        p=urlsplit(url)
        if self.excluded and permitted(p.hostname,self.excluded):raise ValueError('所选网址在排除范围内')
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
            if delay>366*86400:raise ValueError('站点声明的采集间隔过长')
            # An interval limits subsequent reads, never the first article.
            # Do not queue a long wait ahead of another publisher or consume
            # another slot after the caller has cancelled the request.
            while True:
                if self.cancel():raise InterruptedError('已取消')
                with self._schedule_lock:
                    now=time.monotonic()
                    due=self.last[origin]+delay if origin in self.last else 0
                    wait=max(self._next.get(origin,0),due)-now
                    if wait<=0:
                        if len(self._next)>=256:
                            for key in [k for k,v in self._next.items() if v<=now]:del self._next[key]
                        if delay>1:self._next[origin]=now+delay
                        self.last[origin]=now
                        break
                if wait>8:raise ValueError(f'站点限制读取频率，请在 {math.ceil(wait)} 秒后重试')
                time.sleep(min(.1,wait))


def _read_html_with_errors(page,name,label):
    """Last resort for old HTML with a declared charset and a few damaged bytes.

    The caller keeps the original Page and its digest. Never replace bytes in
    a local file, a binary document or the stored web snapshot.
    """
    raw=page.data
    if page.kind not in ('html','htm','xhtml') or b'\0' in raw or raw.startswith(b'%PDF-'):return None
    head=raw[:4096]
    if not re.search(rb'<(?:html|head|meta|body|article)\b',head,re.I):return None
    best=None
    for codec in html_codecs(raw,page.encoding):
        text=raw.decode(codec,'replace')
        bad=text.count('\ufffd')
        if bad>min(512,len(text)//100):continue
        if best is None or bad<best[0]:best=bad,text
    if not best:return None
    doc=parse(best[1].encode('utf-8'),name,kind=page.kind,url=page.url,encoding='utf-8',title=label)
    # Mixed-encoding comments, scripts or navigation are not article text.
    # Inspect visible text separately; keep rare replacement marks in place.
    visible=errors=0
    for part in doc.segments:
        visible+=len(part.body)
        errors+=part.body.count('\ufffd')
    if errors>min(8,max(1,visible//500)) or doc.title.count('\ufffd')>1:return None
    doc.links=[r for r in doc.links if '\ufffd' not in r[1]]
    if doc.body_links is not None:doc.body_links=[r for r in doc.body_links if '\ufffd' not in r[1]]
    return doc


def page_document(page,label=''):
    name=unquote(urlsplit(page.url).path).rstrip('/').split('/')[-1] or urlsplit(page.url).hostname
    try:doc=parse(page.data,name,kind=page.kind,url=page.url,encoding=page.encoding,title=label)
    except ValueError as error:
        if str(error)!='不支持的文本编码':raise
        doc=_read_html_with_errors(page,name,label)
        if doc is None:raise
    if (not label and page.kind=='pdf' and doc.segments and
            re.fullmatch(r'\d{9,}|[a-f0-9]{24,}',doc.title,re.I)):
        # Some repositories use a timestamp as the file name. Use the
        # original heading only when it is unambiguous before the abstract.
        front=[]
        for line in doc.segments[0].body.splitlines()[:10]:
            line=line.strip()
            if re.match(r'摘\s*要\s*[：:]|abstract\b',line,re.I):
                if len(front)==1:doc.title=front[0]
                break
            if re.fullmatch(r'[\u3400-\u9fff]{8,60}|[A-Za-z][A-Za-z :\-]{18,110}',line):
                front.append(line)
    # An index and a chapter can spell the same heading with different
    # traditional variants. Prefer the original heading in that one case,
    # keeping distinct book and section labels intact.
    heading=doc.segments[0].heading if doc.segments else ''
    if label and heading and heading!=doc.title and CHAPTER.match(heading):
        def heading_key(text):
            return ''.join(normal(text).translate(HEADING_FOLD).split())
        if heading_key(heading)==heading_key(doc.title):
            doc.title=heading
    snippet=doc.segments[0].body[:200] if doc.segments else ''
    if BLOCKED.search(doc.title) or blocked_notice(snippet):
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
        cwd=script.parent,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
        env=child_environment({'NATSUM_SKIP_GATEWAY':'1',**{k:os.environ[k] for k in ('SYSTEMROOT','WINDIR','PATH','LANG','TMPDIR','TEMP','TMP')
                                if k in os.environ}}),timeout=24)
    if result.returncode!=0:raise ValueError('公开搜索暂不可用')
    value=json.loads(result.stdout)
    return value['sources']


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
    scope=list(dict.fromkeys(targets or included))
    if len(scope)>8:raise ValueError('最多限制八个站点')
    return scope,excluded


class SearchUnavailable(ValueError):
    def __init__(self):
        super().__init__('公开搜索暂不可用，请稍后重试')


@dataclass(frozen=True)
class SiteRule:
    """Site restrictions from one query, including the shared user scope."""
    sites:tuple
    excluded:tuple

    def allows(self,host):
        return permitted(host,self.sites) and not (self.excluded and permitted(host,self.excluded))

    @classmethod
    def for_query(cls,query,sites=None,excluded=()):
        allowed,blocked=sites_for(query,sites)
        return cls(tuple(allowed),tuple(dict.fromkeys((*excluded,*blocked))))


def _public_rows(rows,rule):
    """Normalize before using a gateway response to decide whether to supplement it."""
    if not isinstance(rows,(list,tuple)):return
    seen=set()
    for row in rows:
        if not isinstance(row,dict):continue
        try:url=canonical(row.get('url'),rule.sites)
        except (ValueError,TypeError):continue
        if url in seen or not rule.allows(urlsplit(url).hostname):continue
        seen.add(url)
        yield {**row,'url':url}


def search_channels(query,limit,mode='auto',cancel=lambda:False,*,include_anonymous=True):
    response=gateway_search(query,limit,mode)
    if LOCAL.match(query):return response
    if cancel():raise InterruptedError('已取消')
    from . import channels
    from .neural import gateway_path
    rule=SiteRule.for_query(query)
    rows=list(_public_rows(response.get('results'),rule))[:limit]
    # The desktop gateway already owns discovery on the public anonymous
    # index, including cooldowns after a throttle. Never repeat that request.
    standalone=include_anonymous and not response and not gateway_path()
    if rows:
        if mode!='quick':
            extra=channels.supplement(query,rows,cancel)
            # An unrelated exact-name hit or a single host must not suppress
            # the remaining built-in sources. Don't query the same index twice.
            groups=[rows,extra]
            if channels.needs_more(query,rows,limit):
                try:groups.append(channels.search(query,limit,mode,cancel,include_anonymous=False))
                except InterruptedError:raise
                except (OSError,SearchUnavailable):pass
            if any(groups[1:]):return {**response,'results':channels.ranked(query,groups,limit)}
        return {**response,'results':rows}
    try:rows=channels.search(query,limit,mode,cancel,include_anonymous=standalone)
    except InterruptedError:raise
    except (OSError,SearchUnavailable):
        if 'results' in response:return {**response,'results':[]}
        raise SearchUnavailable() from None
    return {'results':list(_public_rows(rows,rule))[:limit],'mode':mode,'cache':False,'portable':True,'untrusted':True}


def lookup(query,limit,deep=True,cancel=lambda:False,include_anonymous=True):
    return search_channels(query,limit,'deep' if deep else 'auto',cancel,
                           include_anonymous=include_anonymous).get('results') or []


def discover(query,*,questions=None,sites=None,limit=8,cancel=lambda:False,_origins=None):
    """Reciprocal ranks with source diversity and hard site constraints on every hop."""
    query=public_query(query)
    if LOCAL.match(query):raise ValueError('本地文档仅供离线查询，不能作为公网关键词')
    scope,excluded=sites_for(query,sites)
    if (type(limit)!=int or not 1<=limit<=20 or
            questions is not None and (not isinstance(questions,list) or len(questions)>MAX_QUESTIONS)):
        raise ValueError(f'一次最多 {MAX_QUESTIONS} 个子问题，返回 1–20 个来源')
    queries=[query]
    for q in questions or []:
        q=public_query(q)
        if LOCAL.match(q):raise ValueError('不能将本地文档搜索转为联网查询')
        if normal(q) not in set(map(normal,queries)):queries.append(q)
    if len(queries)==1:
        pieces=[p.strip() for p in re.split(r'[；;\n]|(?<=[?？])\s*',query) if len(p.strip())>=4]
        if len(pieces)>1:queries+=pieces[:3]
    if cancel():raise InterruptedError('已取消')
    jobs=[]
    from .neural import gateway_path
    def chinese(q):return bool(re.search('[\u3400-\u9fff]',q))
    rules=[SiteRule.for_query(q,scope,excluded) for q in queries]
    source=('zh' if chinese(query) else 'en')+'.wikisource.org'
    if (gateway_path() and rules[0].allows(source) and
            (NOVEL.search(query) or '《' in query or any(s.endswith('wikisource.org') for s in scope))):
        jobs.append((wiki,(query,min(10,limit),scope,cancel),0))
    # Seven public keyword searches shouldn't consume seven calls on a
    # quota-limited index. Give the main search and one complementary query
    # access to it. All other public sources still run for each subquestion.
    second=next((i for i,q in enumerate(queries[1:],1) if chinese(q)!=chinese(query)),1)
    for i,q in enumerate(queries):
        qscope=rules[i].sites
        # All requested domains get a first pass. Rotate follow-ups rather
        # than dropping the later topics when a large scope is supplied.
        domains=qscope if not i or len(qscope)<=2 else [qscope[(i-1)%len(qscope)]]
        for domain in domains or ['']:
            if domain and not rules[i].allows(domain):continue
            key=re.sub(r'(?:^|\s)site:[\w.-]+',' ',q,flags=re.I).strip() if domain else q
            qsite=key+' site:'+domain if domain else key
            if len(qsite)>500:raise ValueError('检索词连同站点限制不能超过 500 字')
            jobs.append((lookup,(qsite,min(MAX_READINGS,limit+3),i==0,cancel,i in (0,second)),i))
    results={}
    rank=Counter()
    found=defaultdict(set)
    completed=False
    topics=web_evidence.aspects(query,queries[1:])
    wanted=publications.requested_work(query)
    work=wanted or (publications.title_key(work_title(query)) if NOVEL.search(query) or '《' in query else '')
    def include(rows,topic):
        nonlocal completed
        if rows is None:return
        completed=True
        for pos,item in enumerate(_public_rows(rows,rules[topic])):
            url=item['url']
            title=clean(str(item.get('title') or unquote(urlsplit(url).path)))[:180]
            snippet=clean(str(item.get('snippet') or ''))[:680]
            if BLOCKED.match(title):continue
            contribution=20/(20+pos)*(1 if not topic else .88)
            # Repeated broad results have diminishing value. A distinct
            # article relevant to just one subquestion can still surface.
            rank[url]+=contribution/(1+2*len(found[url]))
            if item.get('focus'):rank[url]+=.38
            found[url].add(topic)
            record={'title':title,'url':url,'snippet':snippet,'evidence':item.get('evidence') or 'snippet',
                    'channel':item.get('source') or 'web'}
            if item.get('publishedAt'):record['publishedAt']=str(item['publishedAt'])[:60]
            if url not in results or record['evidence']=='passage':results[url]=record
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures=[pool.submit(f,*args) for f,args,_ in jobs]
        for index,future in enumerate(futures):
            if cancel():raise InterruptedError('已取消')
            try:
                rows=future.result()
            except InterruptedError:raise
            except ERRORS:continue
            topic=jobs[index][2]
            include(rows,topic)
    if chinese(query) and not wanted and '《' not in query:
        from . import channels
        # Coverage concerns topic words. Eligibility and all later fetches
        # still use exactly the same sites= and site: constraints.
        key=channels.SITE.sub(' ',query).strip()
        # A broad term can have many apparent matches (e.g. a list of
        # institutions) without covering the common subject of the questions.
        # Never derive an unscoped search from a scoped subquestion.
        shared=[i for i,rule in enumerate(rules) if rule==rules[0]]
        terms=[queries[i] for i in shared]
        core=channels._recurring_terms(terms) if not scope and not excluded else {}
        if key and (not results or channels.needs_more(key,results.values(),limit)
                    or core and channels.needs_more(max(core,key=core.get),results.values(),limit)):
            phrases=channels.press_terms(terms,scope,excluded)
            ranked=sorted((r for u,r in results.items() if found[u].intersection(shared)),
                          key=lambda row:-rank[row['url']])
            headings=channels.heading_terms(terms,[topics[i] for i in shared],ranked) if not scope and not excluded else []
            with ThreadPoolExecutor(max_workers=2) as pool:
                extra=[]
                if phrases:extra.append(pool.submit(channels.press,phrases,cancel))
                if headings:extra.append(pool.submit(channels.heading_search,headings,cancel))
                for future in extra:
                    if cancel():raise InterruptedError('已取消')
                    try:include(future.result(),0)
                    except InterruptedError:raise
                    except ERRORS:continue
    subject=web_evidence.shared_subject(topics)
    joined=web_evidence.joined_terms(topics)
    for url,row in results.items():
        title_words=web_evidence.words_in(row['title'],joined)
        words=title_words|web_evidence.words_in(row['snippet'],joined)
        match=max(len(words & t)/max(1,len(t)) for t in topics)
        title_hits=max(len(title_words & t) for t in topics)
        rank[url]+=.88*match+.13*(row['evidence']=='passage')+.12*min(title_hits,3)
        if subject:
            if subject & title_words:rank[url]+=.42
            elif not subject & words:rank[url]-=.65
        if title_hits<2 and not any(web_evidence.meaningful(words,t) for t in topics):
            rank[url]-=.52
        if web_evidence.word_lookup(row['title'],topics):rank[url]-=.8
        if row['channel']=='wikisource':rank[url]+=.3
        if work:
            rank[url]+=publications.match_work(work,row['title'],url)*(1.5 if wanted else .55)
    selected=[]
    domains=Counter()
    covered=set()
    while len(selected)<limit and rank:
        key=max(rank,key=lambda u:rank[u]-.19*min(3,domains[web_evidence.site(u)])+.34*bool(found[u]-covered))
        rank.pop(key)
        selected.append(results[key])
        if _origins is not None:
            _origins[key]=tuple(dict.fromkeys(rules[i] for i in sorted(found[key])))
        domains[web_evidence.site(key)]+=1
        covered.update(found[key])
    if jobs and not completed:raise SearchUnavailable()
    return selected


def validate_range(first,last):
    if any(type(n)!=int for n in (first,last)) or first<1 or last<first or last-first>=300:
        raise ValueError('章节范围无效，每次最多 300 章')


def chapter_links(doc,url):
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
    return numbered or bare


def chapters(doc,url,first,last):
    validate_range(first,last)
    entries=chapter_links(doc,url)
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
    links=getattr(doc,'body_links',None)
    if links is None:links=doc.links
    linked=sum(len(t) for t,_ in links)
    text=sum(len(p.body) for p in doc.segments)
    return (text<65 or len(links)>=8 and linked>text*.7 or
            len(links)>=18 and sum(bool(CHAPTER.match(t)) for t,_ in links)>=8 and text<4000)


def directory(doc,url,start=1):
    """A bounded, readable outline. It is a navigation aid, never a citation."""
    entries=chapter_links(doc,url)
    result={'type':'index','url':url,'title':doc.title,'chapters':len(entries)}
    lines=[]
    budget=4600
    for number,variants in sorted(entries.items()):
        if number<start:continue
        titles=' / '.join(dict.fromkeys(' '.join(label.split()) for label in variants.values()))
        line=f'{number} {titles[:150]}'
        if len(lines)>=160 or len(line)+1>budget:
            result['nextOutlineStart']=number
            break
        lines.append(line)
        budget-=len(line)+1
    if lines:result['outline']='\n'.join(lines)
    return result


def open_candidate(item,sites,topics,cancel,crawl,excluded=(),route=None):
    def validate(url):
        host=urlsplit(canonical(url,sites)).hostname
        if excluded and permitted(host,excluded):raise ValueError('来源跳转到了排除的站点')
        if route is not None:
            # Multiple queries may have found this URL. At least one of
            # their original scopes must cover the entire redirect chain.
            route[:]=[rule for rule in route if rule.allows(host)]
            if not route:raise ValueError('来源跳转超出子问题指定的站点范围')
    def check(url):
        validate(url)
        crawl.check(url)
    if route and len(route)==1:
        sites,excluded=route[0].sites,route[0].excluded
    validate(item['url'])
    page=fetch(item['url'],sites=sites,limit=12*1024**2,timeout=17,cancel=cancel,check=check)
    validate(page.url)
    doc=page_document(page)
    if is_index(doc):
        return directory(doc,page.url,item.get('outlineStart',1)),None
    return list(web_evidence.shortlist(page,doc,item['title'],topics)),(page,doc)


def _citation_root(word):
    """Secondary English inflection match for links only, never for evidence."""
    if not word.isascii() or not word.isalpha() or len(word)<5:return word
    if word.endswith('ied') and len(word)>=6:return word[:-3]+'y'
    base=word.removesuffix('ing') if word.endswith('ing') else word.removesuffix('ed')
    if base!=word and len(base)>4 and base[-1]==base[-2] and base[-1] in 'bdglmnprt':
        base=base[:-1]
    if len(base)>4 and base.endswith('e') and not base.endswith('ee'):base=base[:-1]
    return base if len(base)>=4 else word


def _other_script(word,context):
    cjk=bool(CJK.match(word))
    return any(term.isalpha() and bool(CJK.match(term))!=cjk for term in context)


def _citation_anchors(title,excerpt,requested,joined):
    """Bridge languages only through the actual passage selected on the parent."""
    text=normal(excerpt[:900])
    heading=re.split(r'\s+[|–—-]\s+',title,1)[0]
    terms=web_evidence.words_in(heading,joined)&web_evidence.words_in(text,joined)
    # Publishers often supply the name in another language in parentheses.
    # Require an adjacent topic match. Never infer a translation from a snippet.
    for m in re.finditer(r'\(([^()\n]{2,72})\)',text):
        nearby=web_evidence.words_in(text[max(0,m.start()-32):m.start()],joined)&requested
        if not nearby:continue
        terms.update(w for w in web_evidence.words_in(m[1],joined) if _other_script(w,nearby))
    return {w for w in terms if w.isalpha() and len(w)>=(2 if CJK.match(w) else 4)}


def related(accepted,documents,topics,scope,excluded,visited,cancel,*,reserve=None,unavailable=(),routes=None):
    """Find independent, on-topic references, without querying another search engine."""
    seen={web_evidence.site(row['url']) for row in accepted}
    seen.update(web_evidence.site(failure['url']) for failure in unavailable
                if failure['reason'] in ('HTTP 403','HTTP 429','站点不允许采集该页面'))
    choices={}
    links_by_host=defaultdict(list)
    joined=web_evidence.joined_terms(topics)
    requested=set().union(*topics)
    stems=[set(map(_citation_root,topic)) for topic in topics if len(topic)>=2]
    roots_requested=set(map(_citation_root,requested))
    for row in accepted:
        parent=row['url']
        route=(routes or {}).get(parent)
        _,doc=documents[parent]
        subject=web_evidence.words_in(doc.title,joined)
        anchors=_citation_anchors(doc.title,row.get('excerpt',''),requested,joined)
        other={w for w in anchors if _other_script(w,requested)}
        contextual=roots_requested & set(map(_citation_root,anchors))
        links=getattr(doc,'body_links',None)
        # On an encyclopedia page the reference section is separate from
        # the article. Keep its links as leads, never as quoted passages.
        if links is None or row['site']=='wikipedia.org':links=doc.links
        # A long page may have thousands of internal links before its first
        # bibliography entry. Spend the same inspection budget on external URLs.
        internal=tuple(s+urlsplit(parent).netloc+'/' for s in ('https://','http://'))
        remaining=1200
        for i,(title,href) in enumerate(links):
            if i%128==0 and cancel():raise InterruptedError('已取消')
            if not remaining:break
            if not href.startswith(('http://','https://')) or href.startswith(internal) or len(href)>650:continue
            remaining-=1
            title=title.strip()
            short=len(title)<4
            if short and (len(title)<2 or not (CJK.search(title) or len(title)==3 and title.isalpha())):continue
            # Try archived http: links over TLS only. Never fall back to
            # plaintext or change a non-standard port to make it work.
            archived=href.startswith('http://')
            if archived:href='https://'+href[7:]
            try:url=canonical(href,scope)
            except ValueError:continue
            if url in visited or publications.catalog_record(url):continue
            host=web_evidence.site(url)
            p=urlsplit(url)
            if route and not any(rule.allows(p.hostname) for rule in route):continue
            # A query link might forward hidden parameters, issue a new
            # search, or link to a sign-in/checkout/share operation.
            if (host in seen or p.query or p.path=='/' or '://' in p.path or
                host in ('wikipedia.org','wikimedia.org','wikidata.org','wiktionary.org') or
                excluded and permitted(p.hostname,excluded)):
                continue
            label=web_evidence.words_in(title,joined)
            path=web_evidence.words_in(unquote(p.path),joined)
            if short and not label&(path|anchors):continue
            cited=label|path
            # Prefer references whose title also agrees with the parent.
            # A long article often cites tangential material that shares
            # only the most generic terms with the question.
            score=max(((len(t&label)+.3*len(t&cited)+.2*len(t&label&subject)+.55*len(t&path))/len(t)
                       +.2*len(t&label)/len(label)
                       for t in topics if label&t and len(t&cited)>=min(2,len(t))),default=0)
            if not score:
                # Keep exact links ahead of these weaker leads. A single
                # generic root or an unrelated cross-language URL is not enough.
                names=set(map(_citation_root,label))
                slug=set(map(_citation_root,path))
                roots=names|slug
                score=max((.32*len(t&roots)/len(t) for t in stems if t&names and len(t&roots)>=2),default=0)
                if contextual&names&slug:score=max(score,.22)
                shared=anchors&label
                if shared&requested and (shared&path or len(requested&cited)>=2):
                    score=max(score,.24)
                if len(shared&other)>=2 or shared&other&path and len(label)>1:
                    score=max(score,.18)
            if not score:continue
            if archived:score*=.82
            choice=score,dict(url=url,title=title[:135],site=host,evidence='link',via=parent)
            if reserve is not None:links_by_host[host].append(choice)
            if score>choices.get(host,(0,))[0]:choices[host]=choice
    selected=[]
    seen=Counter()
    while choices and len(selected)<10:
        key=max(choices,key=lambda h:choices[h][0]-.045*seen[choices[h][1]['via']])
        _,choice=choices.pop(key)
        selected.append(choice)
        seen[choice['via']]+=1
        # A stale permalink shouldn't eliminate a specialist publisher.
        # Prefer a second citation to the same work on a different path.
        if reserve is not None:
            others=[(score,other) for score,other in links_by_host[key] if other['url']!=choice['url']]
            if others:
                title=web_evidence.words_in(choice['title'])
                host=urlsplit(choice['url']).hostname
                def preference(option):
                    score,other=option
                    return (web_evidence.words_in(other['title'])==title,
                            urlsplit(other['url']).hostname==host,other['via']!=choice['via'],score)
                reserve[choice['url']]=max(others,key=preference)[1]
    return selected


def research(query,*,questions=None,sites=None,limit=5,urls=None,encoder=None,cancel=lambda:False,crawl=None,
             include_candidates=False,fromChapter=None,toChapter=None,outlineStart=None):
    if type(limit)!=int or not 1<=limit<=MAX_READINGS:raise ValueError(f'深度检索支持 1–{MAX_READINGS} 个来源')
    query=public_query(query)
    if LOCAL.match(query):raise ValueError('本地文档仅供离线查询，不能作为公网关键词')
    if questions is not None:
        if not isinstance(questions,list) or len(questions)>MAX_QUESTIONS:
            raise ValueError(f'一次最多 {MAX_QUESTIONS} 个子问题')
        questions=[public_query(q) for q in questions]
        if any(LOCAL.match(q) for q in questions):raise ValueError('本地文档仅供离线查询')
    scope,excluded=sites_for(query,sites)
    origins={}
    routes={}
    preview=fromChapter is not None or toChapter is not None
    if preview or outlineStart is not None:
        if not isinstance(urls,list) or len(urls)!=1:raise ValueError('请指定一个目录链接')
        if preview:
            if toChapter is None:toChapter=fromChapter
            validate_range(fromChapter,toChapter)
            if toChapter-fromChapter>=3:raise ValueError('一次最多试读三章')
            if outlineStart is not None:raise ValueError('请分别查看目录和试读章节')
        elif type(outlineStart)!=int or not 1<=outlineStart<=99999:raise ValueError('目录起点无效')
    if urls is not None:
        # A follow-up from an agent must only open the links it selected.
        # Do not resubmit the query or add other URLs during this step.
        if not isinstance(urls,list) or not 1<=len(urls)<=MAX_READINGS:
            raise ValueError(f'请选择 1–{MAX_READINGS} 个网页')
        selected=dict.fromkeys(canonical(url,scope) for url in urls)
        if excluded and any(permitted(urlsplit(url).hostname,excluded) for url in selected):
            raise ValueError('所选网址在排除范围内')
        pool=[{'url':url,'title':'','channel':'selected'} for url in selected]
        limit=len(pool)
    else:
        pool=discover(query,questions=questions,sites=scope,limit=min(16,limit*2+2),cancel=cancel,
                      _origins=origins)
    if cancel():raise InterruptedError('已取消')
    crawl=crawl or Crawl(cancel,excluded=excluded)
    index=None
    if preview:
        page=fetch(pool[0]['url'],sites=scope,cancel=cancel,check=crawl.check)
        doc=page_document(page)
        selected=chapters(doc,page.url,fromChapter,toChapter)
        pool=[{'url':link,'title':title,'channel':'selected'} for link,title in selected]
        limit=len(pool)
        index=directory(doc,page.url)
    elif outlineStart is not None:
        pool[0]['outlineStart']=outlineStart
    topics=web_evidence.aspects(query,questions)
    reading_only=urls is not None and not any(topics)
    wanted=publications.requested_work(query)
    documents={}
    fingerprints={}
    original={}
    duplicates=[]
    directories={}
    catalogs=[row for row in pool if publications.catalog_record(row['url'])]
    pool=[row for row in pool if not publications.catalog_record(row['url'])]
    rejected=[]
    pools=[]
    accepted,leads=[],[]
    references=[]
    reserve={}
    linked={}
    # A navigation page, a duplicate or a weak result does not count toward
    # the requested number of sources. Only expand for missing evidence.
    # Independent public references get at most one hop and only during
    # open-ended discovery. A selected URL or a book never triggers a crawl.
    for step in range(4):
        if cancel():raise InterruptedError('已取消')
        if not step:stage=pool[:limit+2]
        elif step==1:
            if urls is not None:break
            if len(accepted)>=limit and len({r['site'] for r in accepted})>=min(3,limit):break
            stage=pool[limit+2:]
        elif step==2:
            if (urls is not None or wanted or not accepted or
                    len({r['site'] for r in accepted})>=min(4,limit)):break
            # A relevant article edged out by the per-site diversity penalty
            # can still cite the best original source.
            sources,_=web_evidence.select(pools,len(documents))
            references=related(sources,documents,topics,scope,excluded,
                               {r['url'] for r in pool}|set(documents)|set(directories),cancel,
                               reserve=reserve,unavailable=rejected,routes=routes)
            stage=references[:min(6,limit+2)]
            references=references[len(stage):]
            pool.extend(stage)
        else:
            count=len({r['site'] for r in accepted})
            if count>=min(4,limit):break
            stage=[reserve[r['url']] for r in rejected
                   if r['url'] in reserve and r['reason'] in ('HTTP 404','HTTP 410')][:2]
            # Try the next independent citations only when previous ones
            # failed to yield enough sites. Never follow their links.
            extra=max(0,min(4,limit)-count-len(stage))
            stage.extend(references[:extra])
            references=references[extra:]
            pool.extend(stage)
        if not stage:continue
        candidates=[]
        with ThreadPoolExecutor(max_workers=4) as ex:
            tasks=[]
            for item in stage:
                rules=routes.get(item['via']) if item.get('via') else origins.get(item['url'])
                # Keep each worker's active alternatives separate. A redirect
                # on one article must not loosen or narrow a sibling article.
                route=list(rules) if rules else None
                tasks.append((item,ex.submit(open_candidate,item,scope,topics,cancel,crawl,excluded,route),route))
            for item,future,route in tasks:
                if cancel():raise InterruptedError('已取消')
                try:rows,data=future.result()
                except InterruptedError:raise
                except ERRORS as err:
                    rejected.append({'url':item['url'],'reason':str(err)[:100] if isinstance(err,ValueError) else '无法打开原文'})
                    continue
                url=data[0].url if data else rows['url']
                if excluded and permitted(urlsplit(url).hostname,excluded):continue
                if route:routes[url]=tuple(dict.fromkeys((*routes.get(url,()),*route)))
                if item.get('via'):linked.setdefault(url,item['via'])
                if not data:
                    directories.setdefault(url,rows)
                    if url!=item['url']:original.setdefault(url,item['url'])
                    continue
                if url in documents:
                    if url!=item['url']:
                        duplicates.append({'url':item['url'],'duplicateOf':url})
                else:
                    signature=identity.fingerprint(data[1],cancel=cancel)
                    copy=next((key for key,value in fingerprints.items()
                               if identity.equivalent(signature,value)),None)
                    if copy:
                        duplicates.append({'url':url,'duplicateOf':copy})
                        if url!=item['url']:original[url]=item['url']
                        continue
                    fingerprints[url]=signature
                    documents[url]=data
                    candidates.extend(rows)
                if url!=item['url']:original.setdefault(url,item['url'])
        if reading_only:
            # A request to inspect the original URLs has no topical hypothesis.
            # Show actual text and return its snapshot for selection. Don't give
            # it a semantic score or turn an empty search into a relevance claim.
            for page,doc in documents.values():
                section=next((p for p in doc.segments if len(p.body.strip())>=65),doc.segments[0])
                accepted.append(dict(type='preview',evidence='preview',title=doc.title,url=page.url,
                                     site=web_evidence.site(page.url),excerpt=section.body[:1000],
                                     section=section.heading,page=section.page,retrievedAt=page.when))
            break
        pools.append((candidates,*web_evidence.semantic(query,candidates,encoder,cancel)))
        if cancel():raise InterruptedError('已取消')
        accepted,leads=web_evidence.select(pools,limit)
    # Catalogue links are for opening by the reader. They never become
    # downloaded editions, chapter text or sources of paragraph quotations.
    leads.extend({'url':row['url'],'title':row['title'] or row['url'],'evidence':'catalog',
                  'author':row.get('snippet','')[:160]} for row in catalogs)
    results={'untrusted':True,'items':accepted,'leads':leads[:limit+4],'directories':list(directories.values())[:4],
             'unavailable':rejected[:6],'candidates':len(pool)+len(catalogs)}
    if duplicates:results['duplicates']=duplicates
    for result in accepted:
        if result['url'] in original:result['requestedUrl']=original[result['url']]
        if result['url'] in linked:result['via']=linked[result['url']]
    if include_candidates:
        # Ranking decides which pages to open first. It does not decide which
        # works the model can consider. Keep alternatives clearly labelled,
        # including weakly ranked readings and unvisited discovery records.
        shown={row['url'] for row in [*accepted,*results['directories'],*results['leads'],*duplicates,*rejected]}
        shown.update(original.values())
        samples={}
        for passages,_,_ in pools:
            for passage in passages:samples.setdefault(passage.source,passage)
        for lead in results['leads']:
            # Low lexical overlap can be a translation, alias or edition.
            # Let the model inspect it without silently indexing it.
            sample=samples.get(lead['url'])
            if sample:
                lead.update(evidence='preview',section=sample.section,page=sample.page,
                            preview=sample.text[:500 if urls else 260])
        options=[]
        for entry in pool:
            url=entry['url']
            if url in shown:continue
            candidate={'url':url,'title':entry['title'] or url,'evidence':'lead'}
            if entry.get('snippet'):candidate['preview']=entry['snippet'][:180]
            options.append(candidate)
        options.extend(references[:4])
        results['alternatives']=options
        for row in (*accepted,*results['directories'],*results['leads'],*options):
            row['site']=web_evidence.site(row['url'])
            if wanted:
                match=publications.match_work(wanted,row.get('title',''),row['url'])
                row['titleMatch']=('other','edition-or-part','exact')[match]
    if index is not None:results['directories']=[index]
    # Keep the first useful outline while discovering. The agent can inspect
    # any other directory separately by URL without a second public query.
    show=include_candidates
    for entry in results['directories']:
        if not show:
            entry.pop('outline',None)
            entry.pop('nextOutlineStart',None)
        elif entry.get('outline'):show=False
    # Never store a search snippet or a failed page.
    return results,[documents[r['url']] for r in accepted]
