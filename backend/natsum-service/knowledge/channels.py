"""Public discovery for hosts without the workbench Unix gateway.

Ports the workbench's direct catalogs and typed records to the stdlib transport.
The general DSH engines run concurrently. A directory or an API record is a
lead only; web.research reopens article URLs before using them as evidence.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from collections import Counter, OrderedDict
import html
import json
import re
import threading
import time
from urllib.parse import quote, urlencode, unquote, urljoin, urlsplit
from xml.etree import ElementTree as ET

from . import web,publications
from .documents import html_page
from .retrieval import normal, query_terms, terms

# Same catalogs as local-retrieval/public.py. Do not copy the user's database.
CATALOGS={
 'python':('https://docs.python.org/3/objects.inv',r'python|asyncio|pathlib|sqlite3|dataclasses|itertools|concurrent\.futures|functools|multiprocessing'),
 'sqlite':('https://www.sqlite.org/docs.html',r'sqlite|fts5|sqlite3'),
 'github':('https://docs.github.com/en/rest',r'github|octokit'),
 'playwright':('https://playwright.dev/sitemap.xml',r'playwright'),
 'redis':('https://redis.io/docs/latest/sitemap.xml',r'redis|redis-cli'),
 'searxng':('https://docs.searxng.org/objects.inv',r'searxng'),
 'mac':('https://support.apple.com/zh-cn/guide/activity-monitor/welcome/mac',r'活动监视器|activity monitor|macOS.*内存'),
 'vscode':('https://code.visualstudio.com/docs',r'vs ?code|visual studio code'),
 'node':('https://nodejs.org/api/',r'nodejs|node\.js'),
 'numpy':('https://numpy.org/doc/stable/objects.inv',r'numpy|ndarray'),
 'pandas':('https://pandas.pydata.org/docs/objects.inv',r'pandas|dataframe'),
 'rust':('https://doc.rust-lang.org/book/',r'\brust\b|rustlang'),
 'docker':('https://docs.docker.com/sitemap.xml',r'docker|compose\.yaml'),
 'pytorch':('https://docs.pytorch.org/docs/stable/objects.inv',r'pytorch|torch\.'),
}
PAPER=re.compile(r'论文|研究现状|文献|预印本|学术|综述|paper\b|research|preprint|arxiv|doi\b|crossref',re.I)
MEDICAL=re.compile(r'医学|临床|pubmed|clinical|europepmc|systematic review|meta.analysis',re.I)
ISSUE=re.compile(r'报错|调试|异常排查|stack\s*overflow|traceback|exception|error:|debug\b',re.I)
SITE=re.compile(r'(?i)(?:^|\s)-?site:\S+')
CACHE=OrderedDict()
LOCK=threading.Lock()
PAUSED={}
LIMIT=threading.BoundedSemaphore(10)
COMMON=set('docs official documentation guide manual api latest reference site using python sqlite www org com net the and a an or of'.split())

def row(url,label,snippet,channel,evidence='record'):
    def plain(value):
        return html.unescape(re.sub(r'<[^>]{0,200}>','',str(value or ''))).strip()
    return {'url':url,'title':plain(label)[:180],'snippet':plain(snippet)[:520],
            'source':channel,'evidence':evidence}


def cached_catalog(key,cancel):
    now=time.monotonic()
    with LOCK:
        if key in CACHE and CACHE[key][0]>now:
            CACHE.move_to_end(key)
            return CACHE[key][1]
    url=CATALOGS[key][0]
    domain=urlsplit(url).hostname
    scope=[domain.removeprefix('www.')]
    inventory=url.endswith('.inv')
    page=web.fetch(url,sites=scope,timeout=6,limit=4*1024**2,cancel=cancel,inventory=inventory)
    raw=page.data
    links={}
    def add(label,href):
        if len(links)>=18000 or not href or href.startswith(('#','javascript:')):return
        try:dest=web.canonical(urljoin(page.url,href),scope)
        except ValueError:return
        path=unquote(urlsplit(dest).path)
        if len(path)>250 or dest==url:return
        if dest not in links:links[dest]=[label[:120],path]
    if inventory:
        records=raw.split(b'\n',4)
        if len(records)!=5 or not records[0].startswith(b'# Sphinx inventory version 2'):return []
        listing=web.decompress_body(records[-1],'deflate',16*1024**2)
        for line in listing.decode('utf-8','replace').splitlines()[:120000]:
            m=re.fullmatch(r'(.+?)\s+(\S+:\S+)\s+-?\d+\s+(\S+)\s+(.+)',line)
            if m and m[2] in ('std:doc','py:module','py:class','py:function'):
                add(m[4] if m[4]!='-' else m[1],m[3].rstrip('$'))
    elif page.kind=='xml' or url.endswith('.xml'):
        for dest in re.findall(rb'<loc>\s*([^<]{1,320})\s*</loc>',raw)[:18000]:
            href=html.unescape(dest.decode('utf-8','replace'))
            add(unquote(urlsplit(href).path).strip('/').replace('/',' · '),href)
    else:
        for label,link in html_page(raw,page.url,page.encoding)[2]:add(label,link)
    rows=[(url,*values) for url,values in links.items()]
    with LOCK:
        CACHE[key]=now+7200,rows
        if len(CACHE)>5:CACHE.popitem(last=False)
    return rows


def documents(q,key,cancel):
    words=(set(query_terms(q))|set(re.findall(r'[a-z][a-z0-9_]{2,}',normal(q))))-COMMON-{key}
    if key=='playwright' and re.search('getby|locator|定位[器符]',q,re.I):words.add('locators')
    if not words:return []
    ranked=[]
    for url,label,path in cached_catalog(key,cancel):
        name=normal(label)
        location=normal(path)
        score=sum((2.2 if word in location else 0)+(1 if word in name else 0) for word in words)
        if not score:continue
        score+=.2*('/library/' in location)-len(path)/500
        ranked.append((score,row(url,label,'官方目录 · '+path,key,'index')))
    return [v for _,v in sorted(ranked,key=lambda pair:-pair[0])[:6]]


def read_api(base,params,cancel,*,size=1024**2):
    page=web.fetch(base+'?'+urlencode(params),sites=[urlsplit(base).hostname],timeout=6,limit=size,cancel=cancel)
    return json.loads(page.data)


def records(channel,query,cancel):
    if channel=='wiki':
        lang='zh' if re.search('[\u3400-\u9fff]',query) else 'en'
        base='https://'+lang+'.wikipedia.org'
        r=read_api(base+'/w/api.php',dict(action='query',list='search',srnamespace=0,srlimit=6,
                   format='json',srsearch=query),cancel)
        return [row(base+'/wiki/'+quote(x['title'].replace(' ','_')),x['title'],x['snippet'],channel,'snippet')
                for x in r['query']['search']]
    if channel=='crossref':
        data=read_api('https://api.crossref.org/works',{'rows':6,'select':'DOI,title,abstract,container-title,published',
                      'query.bibliographic':query},cancel)
        return [row('https://doi.org/'+quote(x['DOI']),x['title'][0],x.get('abstract') or
                   ', '.join(x.get('container-title',[])),channel) for x in data['message']['items'] if x.get('title')]
    if channel in ('openalex','openlibrary'):
        # One bounded, anonymous metadata request. Never forward account
        # state, links in metadata or an article's text to another provider.
        title=web.work_title(query) if channel=='openlibrary' else query
        if not title.strip():return []
        with LOCK:
            if PAUSED.get(channel,0)>time.monotonic():return []
            PAUSED[channel]=time.monotonic()+1.2
        if channel=='openalex':
            data=read_api('https://api.openalex.org/works',
                          {'search':title,'per_page':6,'select':'title,doi,locations'},cancel)
            return [row(*fields,channel) for fields in publications.arxiv_records(data)]
        data=read_api('https://openlibrary.org/search.json',
                      {'title':title,'limit':8,'fields':'title,author_name,id_project_gutenberg'},cancel)
        return [row(*fields,channel,'index') for fields in publications.book_records(data)]
    if channel=='arxiv':
        terms=re.findall(r'[\w-]+',query)[:10]
        if not terms:return []
        with LOCK:
            if PAUSED.get(channel,0)>time.monotonic():return []
            PAUSED[channel]=time.monotonic()+3.2
        args={'search_query':' AND '.join('all:'+word for word in terms),'start':0,'max_results':6}
        page=web.fetch('https://export.arxiv.org/api/query?'+urlencode(args),sites=['export.arxiv.org'],
                       timeout=7,limit=750000,cancel=cancel)
        if b'<!' in page.data:raise ValueError('文献数据格式无效')
        out=[]
        for item in ET.fromstring(page.data).findall('{*}entry'):
            identifier=item.findtext('{*}id','').split('/abs/')[-1]
            if not re.fullmatch(r'(?:[a-z-]+/)?[0-9.v]+',identifier):continue
            out.append(row('https://arxiv.org/abs/'+identifier,item.findtext('{*}title'),
                           item.findtext('{*}summary'),channel))
        return out
    if channel=='europe-pmc':
        data=read_api('https://www.ebi.ac.uk/europepmc/webservices/rest/search',
                      dict(format='json',resultType='core',pageSize=6,query=query),cancel,size=1800000)
        return [row('https://europepmc.org/article/'+quote(x['source'])+'/'+quote(x['id']),x['title'],
                      x.get('abstractText') or x.get('authorString'),channel) for x in data['resultList']['result']]
    if channel=='stackoverflow':
        data=read_api('https://api.stackexchange.com/2.3/search/advanced',
                      dict(site='stackoverflow',pagesize=6,sort='relevance',order='desc',q=query),cancel)
        if data.get('backoff'):
            with LOCK:PAUSED[channel]=time.monotonic()+int(data['backoff'])
        return [row(x['link'],x['title'],', '.join(x.get('tags',[])),channel) for x in data['items']]
    if channel=='gutenberg':
        # Metadata only. Open and verify the actual page separately.
        title=web.work_title(query)
        if not title or title==query and re.fullmatch(r'(?i)(project )?gutenberg',query):return []
        data=read_api('https://gutendex.com/books/',dict(search=title,copyright='false'),cancel)
        return [row('https://www.gutenberg.org/ebooks/'+str(x['id']),x['title'],
                ', '.join(a['name'] for a in x['authors']),channel,'index')
                for x in data['results'][:8] if x['copyright'] is False]
    return []


def ranked(query,groups,limit):
    sites,excluded=web.sites_for(query,None)
    pool={}
    score=Counter()
    words=set(query_terms(SITE.sub('',query)))
    work=publications.requested_work(query)
    if not work and (web.NOVEL.search(query) or '《' in query):
        work=publications.title_key(web.work_title(query))
    for items in groups:
        seen=set()
        for pos,entry in enumerate(items[:12]):
            try:
                url=web.canonical(entry.get('url'),sites)
                host=urlsplit(url).hostname
                if excluded and web.permitted(host,excluded):continue
                key=urlsplit(url)._replace(scheme='',netloc=host.removeprefix('www.')).geturl().rstrip('/')
            except (ValueError,TypeError,AttributeError):continue
            if key in seen:continue
            seen.add(key)
            score[key]+=20/(20+pos)
            if key not in pool or entry.get('evidence') in ('record','passage'):
                pool[key]={**entry,'url':url}
    for key,r in pool.items():
        title=set(terms(str(r.get('title') or '')+' '+unquote(urlsplit(r['url']).path)))
        body=set(terms(str(r.get('snippet') or '')))
        score[key]+=(1.35*len(title & words)+.8*len(body & words))/max(1,len(words))
        if r.get('evidence') in ('record','index'):score[key]+=.3
        if work:score[key]+=.75*publications.match_work(work,r.get('title') or '',r['url'])
    return [pool[k] for k in sorted(score,key=score.get,reverse=True)[:limit]]


def edition_channels(query,allowed):
    if (PAPER.search(query) or 'site:arxiv.org' in query.lower()) and allowed('arxiv.org'):
        yield 'openalex'
    if re.search(r'(?i)gutenberg|public domain|novel|ebook',query) and allowed('www.gutenberg.org'):
        yield 'openlibrary'


def keywords(text):
    return re.sub(r'(?i)\b(papers?|arxiv|preprint|crossref|doi)\b','',text).strip() or text


def supplement(query,rows,cancel):
    """Supplement an existing local gateway only for missing specialist sources."""
    sites,excluded=web.sites_for(query,None)
    def allowed(domain):return web.permitted(domain,sites) and not (excluded and web.permitted(domain,excluded))
    existing=set()
    for item in rows:
        try:existing.add(urlsplit(web.canonical(item.get('url'),sites)).hostname)
        except (ValueError,TypeError,AttributeError):continue
    domains={'openalex':'arxiv.org','openlibrary':'www.gutenberg.org'}
    extras=[]
    for channel in edition_channels(query,allowed):
        if cancel():raise InterruptedError('已取消')
        if domains[channel] in existing:continue
        try:
            with LIMIT:extras.extend(records(channel,keywords(SITE.sub('',query).strip()),cancel))
        except InterruptedError:raise
        except (*web.ERRORS,LookupError,AttributeError):continue
    return extras


def search(query,limit,mode,cancel=lambda:False):
    """Fan out on intent. Never query an intranet name or a local index via web."""
    query=web.public_query(query)
    if web.LOCAL.match(query):raise ValueError('本地文档目录暂不可用，未联网')
    sites,excluded=web.sites_for(query,None)
    def allowed(domain):return web.permitted(domain,sites) and not (excluded and web.permitted(domain,excluded))
    key=SITE.sub('',query).strip()
    jobs=[('native',web.portable,(query,min(10,limit)))]
    for channel,(url,match) in CATALOGS.items():
        if re.search(match,query,re.I) and allowed(urlsplit(url).hostname):
            jobs.append((channel,documents,(key,channel,cancel)))
    if mode!='quick':
        sources=[]
        if PAPER.search(query) or 'arxiv.org' in sites:
            if allowed('arxiv.org'):sources.append('arxiv')
            if allowed('doi.org'):sources.append('crossref')
        if MEDICAL.search(query) and allowed('europepmc.org'):sources.append('europe-pmc')
        if ISSUE.search(query) and allowed('stackoverflow.com'):sources.append('stackoverflow')
        if re.search(r'(?i)gutenberg|public domain|novel|ebook',query) and allowed('www.gutenberg.org'):
            sources.append('gutenberg')
        sources.extend(edition_channels(query,allowed))
        if not sources and len(jobs)==1 and (not sites or any(s.endswith('wikipedia.org') for s in sites)):
            sources.append('wiki')
        if web.NOVEL.search(query) or '《' in query or any(s.endswith('wikisource.org') for s in sites):
            jobs.append(('wikisource',web.wiki,(key,min(limit,8),sites,cancel)))
        query_text=keywords(key)
        jobs.extend((channel,records,(channel,query_text,cancel)) for channel in sources)
    def run(channel,func,args):
        if cancel() or PAUSED.get(channel,0)>time.monotonic():return []
        try:
            with LIMIT:
                if cancel():return []
                return func(*args)
        except (*web.ERRORS,ET.ParseError,LookupError,AttributeError) as error:
            if str(error) in ('HTTP 429','HTTP 403'):
                with LOCK:PAUSED[channel]=time.monotonic()+90
            return []
    with ThreadPoolExecutor(max_workers=5) as pool:
        tasks=[pool.submit(run,*args) for args in jobs[:6]]
        hits=[task.result() for task in tasks]
    if cancel():raise InterruptedError('已取消')
    return ranked(query,hits,limit)
