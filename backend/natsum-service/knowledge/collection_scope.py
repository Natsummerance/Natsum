"""Explicit source counts are constraints on a new collection, not relevance scores."""
from __future__ import annotations

from dataclasses import dataclass
import re
from urllib.parse import urlsplit
from .web_evidence import site

QUOTED = re.compile(r'「([^」\n]+)」|『([^』\n]+)』|《([^》\n]+)》|“([^”\n]+)”|‘([^’\n]+)’|"([^"\n]+)"|(?<!\w)\'([^\'\n]+)\'(?!\w)')
_CODE_OR_QUOTE=re.compile(r'^[ \t]*>[^\n]*|\x60{3}[\s\S]*?\x60{3}|\x60[^\x60\n]*\x60',re.M)


def request_text(query):
    """Titles and quoted examples cannot grant access or impose a collection quota."""
    return QUOTED.sub(' ',_CODE_OR_QUOTE.sub(' ',query))


_DIGITS = '零一二三四五六七八九'
_WORDS = 'zero one two three four five six seven eight nine ten eleven twelve'.split()
_NUMBER = r'(?:[1-9]\d?|(?![百千])[一二两兩三四五六七八九]?十[一二三四五六七八九]?|[一二两兩三四五六七八九]|' + '|'.join(_WORDS[1:]) + r')'
_UNIT = (r'(?<![\d十百])(?P<count>' + _NUMBER + r')\s*'
         r'(?:(?P<documents>篇|份|articles?\b|documents?\b|reports?\b)|'
         r'(?:个|個|家|处|種|种)?\s*(?:相互|互相|各)?(?:不同|独立|獨立|不同的|独立的)?\s*'
         r'(?P<sites>网站|網站|站点|站點|域名|(?:distinct\s+|different\s+|independent\s+)?(?:web)?sites?\b|domains?\b))')
_COUNTS = re.compile(_UNIT,re.I)
_UP_TO = re.compile(r'至多|最多|不(?:要|应|可|得|能)?超过|不多于|up to|at most|no more than',re.I)
_APPROX = re.compile(r'不少于|至少|不低于|大约|约|至少要|around|about|at least|no fewer than',re.I)


# Known encyclopedia entries may be useful leads even for a primary-source
# brief. Never infer credibility (or lack of it) from an unfamiliar domain.
_REFERENCE=r'(?:维基百科|維基百科|百度百科|互动百科|搜狗百科|百科(?:全书|全書|条目|條目)?|Wikipedia\b|encyclop(?:ae|e)dias?\b)'
EXCLUDE_REFERENCE=re.compile(
    r'(?<!不要)(?<!不用)(?<!不)(?:排除|剔除|过滤掉|避开|不要|请勿|不收|别用|不用|不含|不选|不采纳|禁止|拒绝|不得)'
    r'(?:收录|收集|使用|用|下载|引用|导入|选择|任何|各类|所有|的|\s)*'+_REFERENCE+
    r'|\b(?:exclude|excluding|avoid|without|no|do not (?:include|use|cite))\s+(?:any\s+)?'+_REFERENCE,re.I)
# An exclusion with a specific object narrows a selection. It does not cancel
# the user's request to build a library. Keep the original brief for review.
_SOURCE_FILTER=re.compile(
    r'(?:不要|请勿|不许|禁止|别|避免|不)(?:再|去|直接|自动|任何|使用|用|收录|收集|选取|选|引用|'
    r'参考|下载|导入|保存|添加|采纳|查阅|查|访问|打开|\s){0,6}'
    r'(?:付费推广|推广|商业广告|广告|软文|营销(?:号|文|网站|软文)?|转载|转发|聚合|搬运|二手资料|虚构作品|'
    r'摘要|目录|首页|导航|百科|维基百科|百度百科)(?:页(?:面)?|稿|文章|内容|链接|网站|站点|资料|来源)?'
    r'(?=$|[\s，。；：、！？,;:!?]|和|与|或|及)|'
    r"\b(?:do not|don['’]t|never|avoid|without|exclude)\s+"
    r'(?:(?:use|using|include|including|cite|citing|collect|collecting|save|saving|download|downloading|any)\s+){0,3}'
    r'(?:ads?|advertisements?|promotional (?:pages?|sites?|content)|sponsored (?:posts?|content)|'
    r'reprints?|reposts?|secondary sources?|marketing (?:pages?|sites?|content))\b',re.I)


def without_source_filters(text):
    return _SOURCE_FILTER.sub(' ',EXCLUDE_REFERENCE.sub(' ',text))


_REFERENCE_NAMED=re.compile(_REFERENCE,re.I)
_ONLY_RECORDS=re.compile(
    r'(?<!不)(?<!不要)(?<!别)(?<!并非)(?<!不必)(?:只|仅|僅)(?:看|参考|收录|收集|收|读|使用|用|选|找|限于|限|接受|允许|要)'
    r'[^，,。；;！？!?\n]{0,40}?(?:一手(?:史料|资料|来源|原文|报道)|第一手|原始(?:记录|档案|文献)|'
    r'工作(?:记录|日志|日记)|从业记录|访谈|采访|纪实报道|新闻报道|口述史|现场报道|实地报道)|'
    r'(?<!not )\bonly\s+(?:use\s+|collect\s+|include\s+)?(?:primary sources?|first[- ]hand accounts?|'
    r'interviews?|field reports?|original records?)\b|'
    r'\b(?:primary sources?|first[- ]hand accounts?|interviews?|field reports?) only\b',re.I)


def reference_only(brief):
    """Require an explicit exclusion or an exclusive request for original accounts."""
    if EXCLUDE_REFERENCE.search(brief):return True
    return bool(_ONLY_RECORDS.search(brief) and not _REFERENCE_NAMED.search(brief))


def encyclopedia(url):
    parsed=urlsplit(url)
    host=(parsed.hostname or '').rstrip('.')
    if any(host==d or host.endswith('.'+d) for d in ('wikipedia.org','baike.baidu.com','baike.com',
                                                      'baike.so.com','baike.sogou.com','encyclopedia.com')):
        return True
    return host in ('britannica.com','www.britannica.com') and parsed.path.startswith((
        '/topic/','/place/','/technology/','/science/','/biography/','/animal/','/art/','/event/'))


def _number(raw):
    if raw.isdecimal():return int(raw)
    if raw.lower() in _WORDS:return _WORDS.index(raw.lower())
    raw=raw.replace('两','二').replace('兩','二')
    if '十' not in raw:return _DIGITS.index(raw)
    a,b=raw.split('十')
    return (_DIGITS.index(a) if a else 1)*10+(_DIGITS.index(b) if b else 0)


@dataclass(frozen=True)
class Coverage:
    sites:int=0
    articles:int=0

    def hint(self):
        pieces=[]
        if self.articles:pieces.append(f'去重后共 {self.articles} 份')
        if self.sites:pieces.append(f'至少 {self.sites} 个独立网站，同站不同语言或移动版只算一站')
        return '，'.join(pieces)

    def progress(self,count,distinct):
        info={}
        if self.sites:info.update(minSites=self.sites,missingSites=max(0,self.sites-distinct))
        if self.articles:info.update(target=self.articles,remaining=max(0,self.articles-count))
        if info.get('remaining') or info.get('missingSites'):
            info['next']='本库还没达到指定范围。继续查找未覆盖的原文和网站，在同一库补充。无法补足时说明实际缺口。'
        return info

    def conflict(self,proposed,existing):
        """Reject only a provably impossible allocation. Never auto-substitute a page."""
        links=set(existing)|set(proposed)
        domains={site(url) for url in links}
        if self.articles and (len(links)>self.articles or
                len(domains)+self.articles-len(links)<self.sites):
            return {'sites':sorted(domains),'siteCount':len(domains),'proposedCount':len(links),
                    'next':f'未写入。范围要求{self.hint()}。请自行改选其他站点的候选，必要时继续搜索。'}
        return None


# Ignore counts of the user's own outputs and unrelated quantities. When the
# request is ambiguous, the model chooses the size of the collection.
_WRITING = re.compile(r'(?:(?:撰|续|试|改|编)?写|创作|起草|输出|生成|发表|写成|写作|写出|写完|'
                      r'\b(?:write|draft|compose|generate)\b)[^，。！？,.;\n]{0,11}$',re.I)
_UNRELATED = re.compile(r'工作|任务|礼物|建议|方案|作业|合同|问卷|表格|答案|提纲|大纲|饭|薪水|工资|感情')
_MULTI = re.compile(r'(?:(?:多[家个個]?|多个不同|多家不同)(?:网站|網站|站点|站點)|跨站(?:点|點)?|多站(?:点|點)?(?:搜索|收集|查找|查证|检索))|'
                    r'\b(?:multiple|different|several|various)\s+(?:sites?|websites?|domains?)\b',re.I)
_NO_MULTI = re.compile(r'(?:不|别|勿|无需|无须|避免)(?:要|用|必|再|需要|许|得)?(?:从|在|查|到|搜索|收集|访问|使用)*$|'
                       r'\b(?:without|(?:do )?not|avoid|no need to)(?: (?:search|use|from|across|on|consult))*$',re.I)


def _many_sites(query):
    for match in _MULTI.finditer(query):
        if not _NO_MULTI.search(query[max(0,match.start()-42):match.start()].rstrip()):return True
    return False


_BOUNDARY = re.compile(r'[，。！？,;；!?\n]')


def requested(query):
    """Conservatively recognise an unambiguous brief; leave ranges and estimates to the model."""
    # Strip quoted titles and examples only for quota parsing. The selector
    # and the evidence locator still receive the user's original subject.
    query=request_text(query)
    articles=[]
    sites=[]
    previous=0
    for m in _COUNTS.finditer(query):
        # A qualifier belongs to this count. Do not carry "at least" from
        # "at least three sites" across to a later "collect four articles".
        left=query[max(previous,m.start()-38):m.start()].rstrip()
        previous=m.end()
        clause=_BOUNDARY.split(left)[-1]
        right=query[m.end():m.end()+14].lstrip()
        num=_number(m['count'])
        if re.search(r'[0-9一二两三四五六七八九十](?:到|至|[-~～—])\s*$',left):continue
        if re.match(r'上下|左右|以内|以上|以下|之内|起步|或|到|至',right):continue
        if _UP_TO.search(clause[-15:]):continue
        if m['sites']:
            if num>=2:sites.append(num)
            continue
        if num<2 or _APPROX.search(clause[-16:]):continue
        writing=_WRITING.search(clause)
        if writing and not re.search(r'收|找|筛选|导入|下载|搜集|挑选|collect|find|gather',writing[0],re.I):continue
        if m['documents']=='份' and _UNRELATED.match(right):continue
        if not (re.search(r'收|要|建库|挑|选|筛|找|取|留|存|入库|整理|下载|提供|导入|搜|整合|共|去重|collect|save|gather|find|select|include|with',left[-18:],re.I)
                or re.match(r'公开|原文|文章|资料|报告|报道|来源|文献',right)):continue
        if re.search(r'每[类个组家站项种]|各|分别|每篇|per site|each',left[-12:],re.I):continue
        articles.append(num)
    lower=sites[0] if len(sites)==1 else (2 if not sites and _many_sites(query) else 0)
    count=articles[0] if len(articles)==1 else 0
    if lower>count:count=0
    return Coverage(lower,count)

