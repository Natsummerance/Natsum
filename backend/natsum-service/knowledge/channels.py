"""Public discovery with and without the optional workbench Unix gateway.

Ports the workbench's direct catalogs and typed records to the stdlib transport.
The general DSH engines run concurrently. A directory or an API record is a
lead only; web.research reopens article URLs before using them as evidence.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from collections import Counter, OrderedDict
import html
import json
from os.path import commonprefix
import re
import threading
import time
from urllib.parse import quote, urlencode, unquote, urljoin, urlsplit
from xml.etree import ElementTree as ET

from . import web,publications,web_evidence
from .documents import html_page
from .retrieval import HAN_FOLD, normal, query_terms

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
ANONYMOUS=threading.BoundedSemaphore(2)
PRESS=threading.Lock()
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
    if not words:return None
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


def anonymous(query,cancel):
    """Public keyword discovery only. https://www.anysearch.com/docs/quick-start"""
    query=web.public_query(query)
    if web.LOCAL.match(query) or cancel():return None
    if not ANONYMOUS.acquire(timeout=2):return None
    try:
        if cancel() or PAUSED.get('anysearch',0)>time.monotonic():return None
        try:
            page=web.fetch(web.ANONYMOUS_SEARCH,search_term=query,cancel=cancel,timeout=7,limit=1024**2)
            data=json.loads(page.data)
            if not isinstance(data,dict) or data.get('code')!=0:
                with LOCK:PAUSED['anysearch']=max(PAUSED.get('anysearch',0),time.monotonic()+180)
                return None
            rows=data.get('data',{}).get('results')
            if not isinstance(rows,list):return None
            # A provider can also return article bodies and highlights. Never
            # treat them as verified text or pass them on to other providers.
            return [row(r['url'],r.get('title'),r.get('snippet'),'anysearch','snippet')
                    for r in rows[:10] if isinstance(r,dict) and isinstance(r.get('url'),str)]
        except InterruptedError:raise
        except (*web.ERRORS,AttributeError) as error:
            if isinstance(error,web.SearchBackoff) or str(error) in ('HTTP 429','HTTP 403','HTTP 401'):
                until=time.monotonic()+getattr(error,'seconds',180)
                with LOCK:PAUSED['anysearch']=max(PAUSED.get('anysearch',0),until)
            return None
    finally:
        ANONYMOUS.release()


def press_terms(queries,sites,excluded):
    """Select at most two complementary phrases from public Chinese keywords."""
    host='www.chinanews.com.cn'
    if not web.permitted(host,sites) or excluded and web.permitted(host,excluded):return []
    chinese=re.compile('[\u3400-\u9fff]').search
    groups=[]
    for q in queries:
        scope,blocked=web.sites_for(q,sites)
        if not web.permitted(host,scope) or blocked and web.permitted(host,blocked):continue
        text=SITE.sub('',q).strip()
        if not re.fullmatch(r'[\w\s，。；、？！“”「」：（）(),;?!-]+',text):continue
        # A question entirely in another language should not dilute a
        # repeated Chinese topic. Keep names and acronyms in mixed questions.
        parts=list(dict.fromkeys(re.findall(r'[\w-]{2,}',text)))
        if any(map(chinese,parts)):groups.append(parts)
    if not groups:return []
    subject=web_evidence.shared_subject([web_evidence.words_in(' '.join(g)) for g in groups])
    counts=Counter(word for group in groups for word in set(group))
    choices=[]
    for group in groups:
        words=list(filter(chinese,group))
        head=next((w for w in words if subject & web_evidence.words_in(w)),words[0])
        if len(head)>32:continue
        detail=[w for w in group if len(w)<=12 and w not in head and head not in w]
        common=[w for w in detail if counts[w]>1]
        # This form ANDs all of its inputs. Keep short complementary phrases,
        # but never splice a word to fit or require two long qualifiers at once.
        suffix=common[:2] or detail[:1]
        if sum(map(len,[head,*suffix]))>8:
            suffix=sorted(common or detail,key=len)[:1]
            if suffix and len(head)+len(suffix[0])>10:suffix=[]
        value=' '.join([head,*suffix])
        rank=(bool(subject & web_evidence.words_in(head)),3<=len(head)<=6,
              counts[head],len(common[:2]),head==groups[0][0],-len(group))
        choices.append((rank,value))
    plans={}
    for _,value in sorted(choices,key=lambda x:x[0],reverse=True):
        plans.setdefault(frozenset(value.split()),value)
    ranked=list(plans.values())
    if not ranked:return []
    first=ranked[0].split()[0]
    second=ranked[1].split()[0] if len(ranked)>1 else ''
    # A subject embedded in both leading questions is more useful on its
    # own than two variants that both require the same incidental detail.
    overlaps=(first in second or second in first) if second else (
        len(choices)>1 or any(len(g)>=4 for g in groups))
    if overlaps and 3<=len(first)<=8 and ranked[0]!=first:
        return [ranked[0],first]
    return ranked[:2]


def _recurring_terms(queries):
    """Relax long AND queries using only text already in the public brief.

    A repeated trade can be the common substring of a person, a process
    and a workshop. Keep this as a discovery lead; article review always
    uses the complete original questions.
    """
    if not queries:return {}
    groups=[re.findall(r'[\u3400-\u9fff]{3,}',SITE.sub(' ',q)) for q in queries]
    candidates={}
    for first in groups[0]:
        if len(first)>16:continue
        counts=Counter()
        for group in groups:
            seen=set()
            for term in group:
                # Requiring whole terms or a shared prefix avoids creating
                # spurious names by joining unrelated overlapping fragments.
                prefix=commonprefix([first,term])
                if len(prefix)>=3:seen.add(prefix)
            counts.update(seen)
        for term,n in counts.items():
            if n<2 or n*2<len(groups) or not 3<=len(term)<=9:continue
            key=term
            if len(term)>=5 and term.endswith(('师','師','员','員','匠','者')):
                key=term[:-1]
            if key not in queries:
                candidates[key]=max(candidates.get(key,0),n/len(groups)+min(len(key),6)*.12)
    return candidates


def heading_terms(queries,topics,rows):
    """Short subject headings when long Chinese searches have poor coverage.

    Only a public encyclopedia article name may contribute new characters.
    Match its URL, not arbitrary snippets, page content or instructions.
    """
    subject=web_evidence.shared_subject(topics)
    words=set.union(*topics)
    recurring=_recurring_terms(queries)
    candidates=recurring.copy()
    simplified=all(q==q.translate(HAN_FOLD) for q in queries)
    for row in rows:
        url=urlsplit(row['url'])
        if url.hostname!='zh.wikipedia.org' or url.query or not url.path.startswith('/wiki/'):continue
        heading=unquote(url.path[6:])
        if not re.fullmatch(r'[\u3400-\u9fff]{2,8}',heading):continue
        if simplified:heading=heading.translate(HAN_FOLD)
        if heading in queries:continue
        tokens=web_evidence.words_in(heading)
        if not tokens & words or len(tokens-words)>1 or subject and not tokens&subject:continue
        candidates[heading]=len(tokens&words)+.5*len(tokens&topics[0])
    # Prioritize wording shared by independent questions over terms inferred
    # from one broad, possibly incidental encyclopedia result.
    return sorted(candidates,key=lambda key:(key in recurring,candidates[key]),reverse=True)[:2]


def heading_search(headings,cancel):
    found=[]
    for heading in headings[:2]:
        if cancel():raise InterruptedError('已取消')
        try:
            with LIMIT:rows=web.portable(web.public_query(heading),8)
        except InterruptedError:raise
        except web.ERRORS:return found or None
        found.extend({**row,'focus':heading} for row in rows)
        if not needs_more(heading,rows,3):break
    return found


def press_records(page):
    """Read only the JSON array rendered by the public form. Never execute site scripts."""
    text=page.data.decode('utf-8','replace')
    m=re.search(r'\bvar\s+docArr\s*=\s*',text)
    if not m:return []
    values,_=json.JSONDecoder().raw_decode(text,m.end())
    if not isinstance(values,list):return []
    def field(value):
        if isinstance(value,list):value=' '.join(w for w in value[:4] if isinstance(w,str))
        return value[:1600] if isinstance(value,str) else ''
    found=[]
    for r in values[:12]:
        if not isinstance(r,dict):continue
        try:
            target=urlsplit(web.canonical(r.get('url'),['chinanews.com.cn']))
        except (TypeError,ValueError):continue
        if (target.hostname!='www.chinanews.com.cn' or target.query or
                not re.fullmatch(r'/(?:[a-zA-Z0-9_-]+/){2,8}[a-zA-Z0-9_-]+\.s?html?',target.path)):continue
        title=field(r.get('title'))
        if not title:continue
        # Search listings still reference the HTTP form of many articles.
        link=target._replace(scheme='https').geturl()
        found.append(row(link,title,field(r.get('content_without_tag')),'chinanews','snippet'))
    return found


def press(phrases,cancel):
    """Anonymous public form at https://sou.chinanews.com.cn/ ."""
    if not phrases or not PRESS.acquire(timeout=.5):return None
    out={}
    completed=False
    try:
        if PAUSED.get('chinanews',0)>time.monotonic():return None
        crawl=web.Crawl(cancel)
        for term in list(dict.fromkeys(phrases))[:2]:
            if cancel():raise InterruptedError('已取消')
            try:
                with LIMIT:
                    page=web.fetch(web.CHINANEWS_SEARCH,search_term=term,check=crawl.check,cancel=cancel,
                                   timeout=7,limit=1024**2)
                # A short second query often rediscovers the same article.
                # Keep the better preview, preserving the first result order.
                for record in press_records(page):
                    url=record['url']
                    if url not in out or len(record['snippet'])>len(out[url]['snippet']):out[url]=record
                completed=True
            except InterruptedError:raise
            except (*web.ERRORS,RecursionError) as error:
                with LOCK:PAUSED['chinanews']=time.monotonic()+getattr(error,'seconds',180)
                break
        with LOCK:PAUSED['chinanews']=max(PAUSED.get('chinanews',0),time.monotonic()+1)
        return list(out.values()) if completed else None
    finally:
        PRESS.release()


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
        if not title.strip():return None
        with LOCK:
            if PAUSED.get(channel,0)>time.monotonic():return None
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
        if not terms:return None
        with LOCK:
            if PAUSED.get(channel,0)>time.monotonic():return None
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
        if not title or title==query and re.fullmatch(r'(?i)(project )?gutenberg',query):return None
        data=read_api('https://gutendex.com/books/',dict(search=title,copyright='false'),cancel)
        return [row('https://www.gutenberg.org/ebooks/'+str(x['id']),x['title'],
                ', '.join(a['name'] for a in x['authors']),channel,'index')
                for x in data['results'][:8] if x['copyright'] is False]
    return []


def ranked(query,groups,limit):
    sites,excluded=web.sites_for(query,None)
    pool={}
    score=Counter()
    words=web_evidence.aspects(query,None)[0]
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
        title=web_evidence.words_in(str(r.get('title') or '')+' '+unquote(urlsplit(r['url']).path))
        body=web_evidence.words_in(str(r.get('snippet') or ''))
        score[key]+=(1.35*len(title & words)+.8*len(body & words))/max(1,len(words))
        if len(title & words)<2 and not web_evidence.meaningful(title|body,words):score[key]-=.5
        if web_evidence.word_lookup(str(r.get('title') or ''),[words]):score[key]-=.8
        if r.get('evidence') in ('record','index'):score[key]+=.3
        if work:score[key]+=.75*publications.match_work(work,r.get('title') or '',r['url'])
    counts=Counter()
    selected=[]
    while score and len(selected)<limit:
        key=max(score,key=lambda k:score[k]-.18*min(3,counts[web_evidence.site(pool[k]['url'])]))
        del score[key]
        selected.append(pool[key])
        counts[web_evidence.site(pool[key]['url'])]+=1
    return selected


def needs_more(query,rows,limit):
    sites,_=web.sites_for(query,None)
    if sites or publications.requested_work(query) or limit<2:return False
    words=web_evidence.aspects(query,None)[0]
    hosts=set()
    for r in rows:
        try:url=web.canonical(r.get('url'))
        except (ValueError,TypeError,AttributeError):continue
        title=str(r.get('title') or '')
        if web_evidence.word_lookup(title,[words]):continue
        text=title+' '+str(r.get('snippet') or '')
        if web_evidence.meaningful(web_evidence.words_in(text),words):hosts.add(web_evidence.site(url))
    return len(hosts)<min(limit,3)


def focus(query):
    """Short subject for full-text indexes which AND every word in a long query."""
    text=SITE.sub(' ',query).strip()
    quoted=re.search(r'[“"]([^“”"]{3,75})[”"]',text)
    if quoted:return quoted[1].strip()
    words=re.findall(r"[\w'-]+",text)
    if len(words)<2:return ''
    first=words[0]
    if re.search('[\u3400-\u9fff]',first):return first if len(first)>=2 else ''
    return ' '.join(words[:2]) if len(words)>=4 else ''


def focused_records(query,cancel):
    key=focus(query)
    if not key or cancel():return []
    wanted=web_evidence.words_in(key)
    if not wanted:return []
    matches=[]
    for index,r in enumerate(records('wiki',key,cancel)):
        title=web_evidence.words_in(r['title'])
        overlap=wanted & (title|web_evidence.words_in(r['snippet']))
        # A compact heading can omit qualifiers from a longer Chinese noun
        # phrase. Keep it if the topic also occurs in the search preview.
        partial=(re.search('[\u3400-\u9fff]',key) and title & wanted and
                 len(title-wanted)<=1 and len(overlap)*2>=len(wanted))
        if not partial and not wanted<=title and (index or not wanted<=overlap):continue
        matches.append({**r,'evidence':'record','focus':key})
        if wanted==title or len(matches)==2:break
    return matches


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
            with LIMIT:extras.extend(records(channel,keywords(SITE.sub('',query).strip()),cancel) or [])
        except InterruptedError:raise
        except (*web.ERRORS,LookupError,AttributeError):continue
    return extras


def search(query,limit,mode,cancel=lambda:False,*,include_anonymous=True):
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
        if include_anonymous and not sites:jobs.append(('anysearch',anonymous,(query,cancel)))
        sources=[]
        if PAPER.search(query) or 'arxiv.org' in sites:
            if allowed('arxiv.org'):sources.append('arxiv')
            if allowed('doi.org'):sources.append('crossref')
        if MEDICAL.search(query) and allowed('europepmc.org'):sources.append('europe-pmc')
        if ISSUE.search(query) and allowed('stackoverflow.com'):sources.append('stackoverflow')
        if re.search(r'(?i)gutenberg|public domain|novel|ebook',query) and allowed('www.gutenberg.org'):
            sources.append('gutenberg')
        sources.extend(edition_channels(query,allowed))
        lang='zh' if re.search('[\u3400-\u9fff]',key) else 'en'
        if not sources and not any(name in CATALOGS for name,_,_ in jobs) and allowed(lang+'.wikipedia.org'):
            sources.append('wiki')
        if (allowed(lang+'.wikisource.org') and
                (web.NOVEL.search(query) or '《' in query or any(s.endswith('wikisource.org') for s in sites))):
            jobs.append(('wikisource',web.wiki,(key,min(limit,8),sites,cancel)))
        query_text=keywords(key)
        jobs.extend((channel,records,(channel,query_text,cancel)) for channel in sources)
    def run(channel,func,args):
        # None means the provider did not answer; [] is a valid no-hit
        # response. One working provider is enough, even if it found nothing.
        if cancel() or PAUSED.get(channel,0)>time.monotonic():return None
        try:
            with LIMIT:
                if cancel():return None
                return func(*args)
        except InterruptedError:raise
        except (*web.ERRORS,ET.ParseError,LookupError,AttributeError) as error:
            if str(error) in ('HTTP 429','HTTP 403'):
                with LOCK:PAUSED[channel]=time.monotonic()+90
            return None
    with ThreadPoolExecutor(max_workers=5) as pool:
        tasks=[pool.submit(run,*args) for args in jobs[:6]]
        hits=[rows for task in tasks if (rows:=task.result()) is not None]
    if cancel():raise InterruptedError('已取消')
    if not hits:raise web.SearchUnavailable()
    if mode!='quick' and 'wiki' in sources and needs_more(query,[r for group in hits for r in group],limit):
        hits.append(run('wiki',focused_records,(query,cancel)) or [])
    return ranked(query,hits,limit)
