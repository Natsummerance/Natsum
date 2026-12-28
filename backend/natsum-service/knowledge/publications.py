"""Recognize editions and keep bibliographic records separate from primary text."""
from __future__ import annotations

import re
from urllib.parse import unquote, urlsplit

from .retrieval import HEADING_FOLD, normal


SITE=re.compile(r'(?i)(?:^|\s)-?site:\S+')
BOOK=re.compile(r'《([^《》]{1,100})》')
DIRECTORY=re.compile(r'目录|目錄|章[节節]列表|\btable of contents\b',re.I)
REQUEST=re.compile(
    r'请|請|帮我|幫我|找一下|查找|搜索|搜尋|检索|下載|下载|收集|导入|全书|全書|'
    r'小说|小說|原文|正文|全文|公版|名著|电子书|电子書|维基文库|維基文庫|'
    r'\b(?:project gutenberg|wikisource|novel|ebook|public domain|gutenberg|fiction)\b',re.I)
SEPARATOR=re.compile(r'\s+[-–—|·]\s+|[|｜]')
DISAMBIGUATION=re.compile(r'消歧[义義]|消歧頁|\bdisambiguation\b',re.I)


def work_title(query):
    titles=BOOK.findall(query)
    if titles:return titles[0].strip()
    key=SITE.sub('',query)
    return REQUEST.sub('',DIRECTORY.sub('',key)).strip(' "“”') or query


def title_key(value):
    return re.sub(r'[_\s《》“”"]+','',normal(value).translate(HEADING_FOLD))


def requested_work(query):
    """Only narrow an explicit book request. Keep criticism and comparisons searchable."""
    key=SITE.sub('',query)
    titles=BOOK.findall(key)
    if len(titles)>1:return ''
    if titles:
        extra=REQUEST.sub('',DIRECTORY.sub('',BOOK.sub('',key)))
        if not extra.strip(' ,，:：?？。!！的'):return title_key(titles[0])
    elif re.search(r'维基文库|維基文庫|\b(?:project gutenberg|wikisource)\b',key,re.I):
        return title_key(work_title(key))
    return ''


def match_work(wanted,title,url):
    """2 for the named work itself, 1 for a page in the work, 0 otherwise."""
    if not wanted or DISAMBIGUATION.search(title):return 0
    p=urlsplit(url)
    name=title
    if (p.hostname or '').endswith('.wikisource.org') and p.path.startswith('/wiki/'):
        name=unquote(p.path[6:])
    name=SEPARATOR.split(name,maxsplit=1)[0]
    if DISAMBIGUATION.search(name):return 0
    root,_,section=name.partition('/')
    key=title_key(root)
    if key==wanted:return 1 if section else 2
    if key.startswith(wanted) and re.fullmatch(r'\([^()]{1,45}\)',key[len(wanted):]):
        return 1
    return 0


def catalog_record(url):
    p=urlsplit(url)
    return p.hostname in ('www.gutenberg.org','gutenberg.org') and bool(re.fullmatch(r'/ebooks/[0-9]+/?',p.path))


ARXIV_ID=re.compile(r'(?:[0-9]{4}\.[0-9]{4,5}|[a-z][a-z.\-]+/[0-9]{7})(?:v[0-9]+)?',re.I)


def arxiv_records(data):
    """Only accept actual arXiv identifiers. Never navigate to an arbitrary location URL."""
    seen=set()
    for item in data.get('results',[]):
        if not isinstance(item,dict) or not item.get('title'):continue
        doi=str(item.get('doi') or '').lower()
        raw=doi.removeprefix('https://doi.org/10.48550/arxiv.') if doi.startswith('https://doi.org/10.48550/arxiv.') else ''
        if not ARXIV_ID.fullmatch(raw):
            for place in item.get('locations') or ():
                if not isinstance(place,dict):continue
                url=str(place.get('landing_page_url') or '')
                if re.match(r'^https?://(?:www\.)?arxiv\.org/abs/',url,re.I):
                    raw=url.split('/abs/',1)[-1]
                    if ARXIV_ID.fullmatch(raw):break
        if not ARXIV_ID.fullmatch(raw) or raw in seen:continue
        seen.add(raw)
        yield 'https://arxiv.org/abs/'+raw,item['title'],'arXiv '+raw


def book_records(data):
    seen=set()
    for item in data.get('docs',[]):
        if not isinstance(item,dict) or not item.get('title'):continue
        ids=item.get('id_project_gutenberg')
        if not isinstance(ids,list):continue
        for number in ids:
            if isinstance(number,str) and re.fullmatch(r'[1-9][0-9]{0,7}',number) and number not in seen:
                seen.add(number)
                authors=', '.join(str(a) for a in (item.get('author_name') or [])[:6])
                yield 'https://www.gutenberg.org/ebooks/'+number,item['title'],authors
                break
