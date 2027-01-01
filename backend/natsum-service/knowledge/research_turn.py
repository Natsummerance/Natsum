"""Turn-local selection of reviewed web pages. No search result is a write grant."""
from collections import Counter, OrderedDict
from concurrent.futures import Future, wait
from copy import copy, deepcopy
import json
import threading
import re
import secrets
from urllib.parse import urlsplit

from . import web, collection_scope, chapter_review, identity, source_review
from .collection_scope import QUOTED, request_text
from .web_evidence import site

LIBRARY = r'(?:知识库|知識庫|资料库|資料庫|语料库|語料庫|素材库|素材庫|文献库|文獻庫|写作库|書庫|书库)'
CREATE = re.compile(
    r'(?:新建|建(?:[一个個座份套]|[立成]|本机|本地|写作)|创建|创立|創建|創立|搭建|做[一个份套]|整理成|收集成|组建|設立|设立)'
    r'[^，,。？！!?\n]{0,48}?' + LIBRARY + r'|建\s*'+LIBRARY+
    r'|'+LIBRARY+r'(?:功能)?(?:里|中|内)?\s*(?:新建|创建|建立)\s*(?:一个|一份)?\s*$|'
    r'建[库庫]|'
    r'\b(?:create|make|build|start|set up)\b[^.!?\n]{0,65}\b(?:knowledge base|library|corpus|collection)\b', re.I)
NEGATIVE = re.compile(r'(?:不[要用需许能必]?|无需|禁止|别|勿|莫|避免)(?:再|去|新|自动|擅自|自行|直接)*'
                      r'(?:创建|創建|建立|建[个一库庫]?|导入|收集|使用|用|选|读|访|查|参考|保存|修改|下载|联网)|'
                      r"\b(?:never|without|do not|don.t|cannot|avoid)\b", re.I)
READ = re.compile(r'使用|利用|只用|选用|改用|选取|请用|从|根据|基于|依照|结合|参考|调用|查阅|读取|检索|查[询找]|'
                  r'^用|帮我用|按照|用我的|查一[下查]|\b(?:use|using|based on|read|from|consult|search)\b', re.I)
NO_READ = re.compile(r'(?:不|请勿|禁止|不要|别|无需|无须|勿|避免)(?:再|要|需|想|允许|可以|应该|得|去|自动|直接|尝试)*'
                     r'(?:使用|利用|用|从|选用?|参考|调用|查[阅询看找]?|读取?|打开|访问|依照|依据|基于|检索|借助|依赖|启用)|'
                     r'(?<![不别勿])(?<!不要)(?:禁用|停用|关闭)|'
                     r"\b(?:never|without|do not|don['’]t|cannot|avoid)\s+"
                     r"(?:use|using|read(?:ing)?|consult(?:ing)?|search(?:ing)?|open(?:ing)?|access(?:ing)?)\b",re.I)
LABEL = re.compile('(?:'+LIBRARY+r'|\b(?:library|knowledge base|corpus|collection)\b)',re.I)


_NON_ACTION = re.compile(
    r'(?:如何|怎么|怎样|教我|请教|有什么办法|能否解释|解释一下)[^，。！？\n]{0,16}(?:创[建立]|新建|建[立一个库]|收集|导入|下载|做[一个份套])|'
    r'(?:建库|创建|建立)[^，。！？\n]{0,28}(?:的步骤|的示例|的例子|的可行性|有什么好处|是什么意思|的原理|有什么用)|'
    r'(?:不|别|勿|禁止|无需|无须|请勿|避免)(?:要|需要|允许|可以|该|得|许|能|必|想|再|去|擅自|自动|真的|实际|直接|自行)*'
    r'(?:新建|创建|建立|建[个库一]?|做[一个份套]|下载|保存|添加|导入|入库|写入|联网|修改|收集)|'
    r'(?:仅|只)(?:能|想|需要|是)?(?:讨论|列出|告诉我|给出方案|列个|看一看|看看|查询|搜索|检索|分析)|'
    r'\b(?:how (?:do|would|can|to)|show me how|explain|don.t|do not|never)\b',re.I)
_LOCAL_ONLY = re.compile(
    r'(?<!不)(?<!不要)(?<!别)(?:只|仅)(?:能|许)?(?:用|使用|读|取|导入|参考|查阅|检索|根据|基于)'
    r'(?:我(?:的|提供的)?)?(?:本地|本机|离线|已选|当前)(?:的)?(?:文档|文件夹?|笔记|资料|语料|素材|'+LIBRARY+r')|'
    r'\b(?:offline only|local files only|only (?:use )?local files)\b',re.I)
_NO_WEB=re.compile(
    r'(?<!不是)(?<!并非)(?:请勿|不要|无需|无须|不用|不必|禁止|别|勿|不允许|不得|不能|不准|不)'
    r'(?:再|去|主动|自动|自行|需要|允许|进行|使用|用|通过|访问|打开|查阅|查找|搜索|检索|查|从|\s){0,5}'
    r'(?:联网|上网|网络|互联网|外网|网页|在线搜索|在线检索|网上搜索|网上查找)'
    r'(?:查询|查找|查阅|查|补充|搜集|搜索|检索|收集|下载|获取|浏览|参考|任何|资料|信息|内容|文献|来源|网页|数据|了|即可|\s){0,4}'
    r'(?=$|或|和|与|、|帮我|新建|建立|创建|建库)|'
    r"\b(?:do not|don['’]t|never|without|no)\s+"
    r'(?:(?:use|using|search|searching|browse|browsing|access|accessing|consult|consulting|go|going|the)\s+){0,3}'
    r'(?:web|internet|network|online)(?: (?:access|research|search(?:es)?|sources?|browsing))?'
    r'(?=\s*(?:$|and\b|or\b))',re.I)
_CONDITIONAL=re.compile(r'如果|假如|要是|倘若|能否|可否|为什么|是否|(?:^|[， ])若|的话|[?？]|'
                        r'\b(?:if|unless|when|whether|why|could you|can you)\b',re.I)
_MIXED=re.compile(r'(?:和|与|及|以及|同时|加上|结合|再|另|也|还|并|加|[、+＋])\s*'
                  r'[^。！？；\n]{0,14}(?:联网|上网|外网|网站|网页|网上|在线|互联网|网络)|'
                  r'[，,]\s*(?:请|去)?(?:联网|上网|网上|在线|查阅网页)|'
                  r'\b(?:and|plus|then|also|with)\b[^.!?;\n]{0,32}\b(?:web|online|internet)\b',re.I)
_SENTENCES=re.compile(r'[。；！;!\n]|\.(?=\s|$)')
_OLD_BOOK=re.compile(
    r'(?:不要|不用|别|不|请勿|避免)(?:再|去|使用|参考|查阅|读|取|用|打开|访问|查|检索){1,5}'
    r'(?:当前|之前|以前|已有|旧|上次|原有|已选|选中|绑定|的|本机){1,5}(?:'+LIBRARY+r'|库|资料|语料)(?=$|[\s，。；、,;])|'
    r"\b(?:do not|don['’]t|avoid)\s+(?:use|using|read|reading|consult|consulting)\s+"
    r'(?:(?:my|the|our)\s+)?(?:previous|old|current|existing|selected)\s+(?:library|corpus|collection|knowledge base)\b',re.I)


def _intent(query):
    return collection_scope.without_source_filters(request_text(query))


# Never infer persistence from search, downloads, tool arguments or past turns.
_DISCUSS=re.compile(
    r'动不动|动辄|老是|总[是要]|每次都|一直[会要]|为什么|怎么又|一旦|假如|假设|是否需要|如果|'
    r'(?:不是|并非|不该|不应该|又自动|竟然|莫名其妙|一上来就|不想让|擅自)[^。？！\n]{0,30}(?:建|入库|导入|写入)|'
    r'(?:建库|建[立成]?[^。，,]{0,22}'+LIBRARY+r')(?:了|的时候|会|就会)|'
    r'(?:关于|有关|谈谈|研究|探讨|不建议|并未|没(?:有)?(?:让|要求|要|叫|请))[^，。？！\n]{0,32}(?:建库|创建|建立|保存|添加|导入|写入)|'
    r'(?:讨论|解释|讲解|介绍|分析|咨询|演示|描述|模拟|翻译|改写|润色|设计|实现|修复|优化|排查|测试)'
    r'[^，。？！\n]{0,28}(?:建|入库|导入|写入|保存|添加)|'
    r'(?:库|庫)(?:的)?(?:方案|操作|逻辑|接口|命令|按钮|代码|脚本|流程|工具|权限|提示|时机|有问题|失败|报错|很慢|教程|需求|原因|机制|问题|应用|功能|页面|面板|模块|函数|系统|产品|插件|网站|程序|服务)|'
    r'(?:有必要|要不要|需不需要|应不应该|该不该)|'
    r'\b(?:if|why|whether|should|would it|how (?:can|to|do)|keeps?|always|whenever|explain|discuss|simulate|'
    r'implement|debug|fix|translate|example of|tutorial|instructions for|build script|'
    r'(?:photo|music|video|game|media|code|software|standard|shared) (?:library|collection)|'
    r'(?:knowledge base|corpus|library) (?:web )?(?:app|application|ui|service|feature|plugin|website|system))\b',re.I)
_DATABASE=re.compile(r'数据库|建表|表结构|迁移脚本|代码库|仓库|\b(?:mysql|postgres(?:ql)?|sqlite\d*|sql|mongodb|database|npm|python|javascript|shared library|unit tests?|test cases?)\b',re.I)
_CANCEL_WRITE=re.compile(
    r'(?:不要|别|无需|无须|不用|避免|禁止|不许|不准|不能|不必|不需要|不想|请勿|拒绝|不得|停止|取消|不)'
    r'(?:再|去|自动|擅自|自己|自行|主动|随便|直接|实际|真的|帮我|给我|进行|任何|新)*'
    r'(?:(?:把|将|对)[^，。,;；！？\n]{0,48}?)?'
    r'(?:[创創搭组构新]?建|做[一个]|保存|存[入到档]|入库|导入|写入|新增|添加|加入|收录|补充|更新|修改(?=[^，。,;；！？\n]{0,15}库))|'
    r"\b(?:do not|don[’']t|never|without|avoid|stop|no)\s+(?:(?:automatically|ever|actually)\s+)*"
    r'(?:creat|build|mak|sav|add|import|stor|append|updat|writ|new (?:library|corpus|knowledge base))',re.I)
_APPEND=re.compile(
    r'(?:保存[至到进]?|存[入到进至]|加[入进到至]|导入|导进|放[入进到]|收录|归入|记入|写入|追加|补充|补到|添加|收进|整理[进到])'
    r'[^，。！？,;；\n]{0,36}?(?:'+LIBRARY+r'|[本该此这原旧]库|库[里中内])|'
    +LIBRARY+r'(?:里|中|内)?\s*(?:加[入进]|导入|收录|写入|追加|添加|补充|保存)|'
    r'\b(?:save|add|import|append|store|put|include|update|expand)\b[^,;.!?\n]{0,65}'+LABEL.pattern,re.I)
_INTO_SELECTED=re.compile(r'入[库庫]|(?:导入|收录|补充到|加入|存[入进到]|添加到|追加到)\s*(?:当前|已选|这个|选中|原来|现有)?(?:的)?库(?:中|里|内|$)|'
                          r'^(?:请|帮我|给我)?导入(?:文档|资料|笔记|原文|语料)(?:和笔记)?$')


def _write_parts(query):
    text=_OLD_BOOK.sub(' ',_intent(query))
    if _CANCEL_WRITE.search(text):return
    for sentence in _SENTENCES.split(text):
        if _DISCUSS.search(sentence):continue
        for part in re.split('[，,]',sentence):
            part=part.strip()
            if not part or _NON_ACTION.search(_NO_WEB.sub(' ',part)):continue
            if _DATABASE.search(part) and not re.search(LIBRARY+r'|\b(?:knowledge base|corpus)\b',part,re.I):continue
            yield part


def new_book_request(query):
    return any(CREATE.search(part) for part in _write_parts(query))


def write_intent(query,*,selected=False):
    append=False
    for part in _write_parts(query):
        if CREATE.search(part):return 'create'
        if _APPEND.search(part) or selected and _INTO_SELECTED.search(part):append=True
    return 'append' if append else None


_READ_REQUEST=re.compile(r'列出|查看|有哪些|有什么|找出|书目|清单|目录|原文|库[内里中]|knowledge_(?:search|read)|'
                         r'\b(?:list|which|show|in|what)\b',re.I)
_ONLY=re.compile(
    r'(?<!不)(?<!别)(?<!不要)(?<!不用)(?<!无需)(?<!不必)(?<!不应)(?<!不能)(?<!不要仅)(?:仅|只|严格|限于|局限于)'
    r'(?:能|许|可|限|以|按|用|看|读|参考|查阅|依据|依照|使用|根据|基于|从|取材于|于){1,4}\s*'
    r'(?:(?:本次|当前|已选|选定|选中|所选|选择|指定|本地|本机|提供|会话|中|的|我|这些|这本|这份|这部|该|此|本)\s*){0,8}'
    r'(?:'+LIBRARY+r'|库[内里中]|语料|原文|原著|材料|资料|文档|书(?:中|籍)?)|'
    r'(?<!not )\b(?:only|exclusively|solely)\s+(?:(?:use|using|from|on|in|the|my|this|selected|local|provided)\s+){0,7}'
    r'(?:library|knowledge base|corpus|sources|material|book)\b',re.I)


def read_requested(query):
    plain=request_text(query)
    return bool(LABEL.search(plain) and (READ.search(plain) or _READ_REQUEST.search(plain)))


def reference_mode(query,*,named=False):
    """A selection permits reading. It never implicitly narrows the answer."""
    from . import study
    plain=request_text(query)
    if _ONLY.search(plain):return 'only'
    if (named or read_requested(query) or study.chapter_scope(plain)
            or study.requests_examples(plain) or re.search(
                r'原文|原著|书中|文中|所选|选中|资料中|资料里|库[内中里]|引用.{0,12}(?:细节|来源|出处)|'
                r'\b(?:selected sources|this book|according to the text)\b',plain,re.I)):
        return 'reference'
    return 'optional'


def declines_network(query,*,bound=False):
    """Explicit offline research only. Never impose a network policy on unrelated tasks."""
    plain=request_text(query)
    if not (bound or CREATE.search(plain) or LABEL.search(plain)):return False
    local_only=False
    for sentence in _SENTENCES.split(plain):
        for part in re.split('[，,]',sentence):
            part=part.strip()
            # A conditional can carry across a comma ("如果资料足够，就不要联网").
            if _CONDITIONAL.search(part):break
            if _NO_WEB.search(part):return True
            if _LOCAL_ONLY.search(part):local_only=True
    return local_only and not _MIXED.search(plain)


def action_request(query):
    # Quoted boilerplate (for example a draft prompt to be reviewed) cannot
    # turn a question about a knowledge base into an import request.
    plain=_intent(query)
    if new_book_request(query):plain=_OLD_BOOK.sub(' ',plain)
    return not _NON_ACTION.search(plain)


def new_public_book(query):
    """The user can delegate choosing a new, unused title, never an existing shelf."""
    plain=_OLD_BOOK.sub(' ',_intent(query))
    return bool(new_book_request(query) and not _NON_ACTION.search(plain)
                and not NEGATIVE.search(plain) and not declines_network(query))


_OBJECT_JOIN=re.compile(r'或(?:者)?|以及|和|与|、|/|\b(?:or|nor|and)\b',re.I)
_LIBRARY_OBJECT=re.compile(
    r'(?:(?:之前|以前|先前|原有|历史|上次|刚才|当前|现有|本机|本地|我的|这个|这些|任何|全部|'
    r'已|所|绑定|关联|勾选|选中|选择|选定|保存|旧|的|从|到|在|原来|会话|本轮|这轮|[「『“《])\s*){0,10}'
    r'(?:'+LIBRARY+r'|库中|库里|资料|語料|语料|文献|素材)(?![库庫]|[之以]外)|'
    r'(?:(?:the|our|my|this|any|previous|existing|selected|saved|local|attached|in|from)\s+){0,7}'
    r'(?:library|libraries|corpus|knowledge base|collection|sources|references)\b',re.I)


_READ_END=re.compile(r'[,，。？！!?;\n；.]|改用|而是|(?:只|仅)(?:用|参考|查阅)|\b(?:but|instead)\b',re.I)
_NAMED_OBJECT=re.compile(r'.{1,100}?'+LABEL.pattern+r'(?![之以]外)',re.I)


def _read_clauses(query):
    # Ignore examples and quoted orders, but preserve the title in an actual
    # request such as “不用「甲」资料库，改用「乙」资料库”.
    raw=collection_scope._CODE_OR_QUOTE.sub(' ',query)
    if not NO_READ.search(raw):return raw,[]
    if new_book_request(query):raw=_OLD_BOOK.sub(' ',raw)
    plain=QUOTED.sub(lambda m:' '*len(m[0]),raw)
    rest=[]
    negative=[]
    cursor=0
    for match in NO_READ.finditer(plain):
        if match.start()<cursor:continue
        end=_READ_END.search(plain,match.end())
        rest.append(raw[cursor:match.start()])
        cursor=end.start() if end else len(plain)
        negative.append(raw[match.end():cursor].strip())
    rest.append(raw[cursor:])
    return ' '.join(rest),negative


def _library_object(clause):
    for part in _OBJECT_JOIN.split(request_text(clause)):
        if _LIBRARY_OBJECT.match(part.strip()) or _NAMED_OBJECT.match(part.strip()):return True
    return False


def declines_read(query):
    return any(map(_library_object,_read_clauses(query)[1]))


def _book_names(db,query):
    names = set()
    for match in QUOTED.finditer(query):
        before=query[:match.start()].rstrip(' \t:：')
        after=query[match.end():].lstrip()
        title=next(x for x in match.groups() if x)
        if (any(m.end()==len(before) for m in LABEL.finditer(before)) or LABEL.match(after)
                or any(m.end()==len(title) for m in LABEL.finditer(title))):
            names.add(title)
    plain=QUOTED.sub(' ',query)
    # Also accept "参考深海档案资料库"/"使用资料库 深海档案".
    # No fuzzy or latest-book fallback. Only names already in this message
    # are returned by SQLite and a suffix collision is ambiguous.
    if LABEL.search(plain):
        for row in db.execute('SELECT name FROM books WHERE length(name)>=2 AND instr(lower(?),lower(name))>0',(plain,)):
            text=re.escape(row['name'])
            if (re.search(text+r'\s*'+LABEL.pattern,plain,re.I)
                    or re.search(LABEL.pattern+r'[\t :：]*'+text+r'(?=$|[\s。！？、，,：:;；.])',plain,re.I)):
                names.add(row['name'])
    return names


def _short_names(db,obj):
    # An exact switch such as "不用甲库，改用乙库" can omit the long
    # library label. Do not infer a library from a substring of an essay.
    title=obj.strip()
    if quote:=QUOTED.fullmatch(title):title=next(x for x in quote.groups() if x)
    return {r['name'] for r in db.execute('SELECT name FROM books WHERE name=? OR name=?',
                                          (title,title.removesuffix('库')))}


def read_choice(store,query,bound=None):
    """Return (paused, turn-only selection). A refusal can never enable a shelf."""
    positive,negative=_read_clauses(query)
    if not store or new_book_request(query):return any(map(_library_object,negative)),None
    if not negative and (bound or not LABEL.search(positive) or not READ.search(positive)):
        return False,None
    plain=request_text(positive)
    with store.db() as db:
        excluded=set()
        for obj in negative:
            names=_book_names(db,obj)
            if not names and _library_object(obj):return True,None
            # "不要使用套话" is a writing preference even if another shelf
            # happens to be titled 套话. Bare names need a switch or a binding.
            if not names and ('改用' in plain or obj.endswith('库')):
                names=_short_names(db,obj)
            elif not names and bound:
                names=_short_names(db,obj).intersection([bound['name']])
            excluded.update(name.casefold() for name in names)
        if bound and not excluded:return False,None
        names=_book_names(db,positive) if READ.search(plain) else set()
        # Without a binding, "不用甲，改用乙" may just be an edit to the
        # user's draft. An abbreviated replacement needs a library cue.
        if excluded and (bound or '库' in plain or any('库' in obj for obj in negative) or LABEL.search(query)):
            for obj in re.findall(r'改用([^,，。？！!?;\n；.]+)',plain):
                if not LABEL.search(obj):names.update(_short_names(db,obj))
        if len(names)!=1:return bool(excluded),None
        name=names.pop()
        row=db.execute('SELECT id,name FROM books WHERE name=?',(name,)).fetchone()
    if not row or row['name'].casefold() in excluded:return bool(excluded),None
    # A switch in the text cannot relax the user's UI selection or chapter limits.
    if bound:return bound['book']!=row['id'],None
    return False,{'book':row['id'],'sources':[],'name':row['name']}


def named_book(store, query):
    return read_choice(store,query)[1]


# Only take explicit domain operators from the user's brief. In particular,
# never append private project text or file names to a rewritten search.
_SITE=re.compile(r'(?<![a-z0-9_./?@=&%+-])(-?)site[:：]\s*((?:[\w-]+\.)+(?:[a-z0-9-]+|[\w-]+))',re.I)


def site_scope(brief,sites=None):
    operators=[]
    for sign,domain in _SITE.findall(brief or ''):
        operators.append(web.public_query(sign+'site:'+web.public_host(domain)))
    allowed,blocked=web.sites_for(' '.join(operators),sites)
    return allowed,set(blocked)


class SelectionError(ValueError):
    """A failed preflight cannot authorize a partial write or a new address."""
    def __init__(self,message,**details):
        super().__init__(message)
        self.receipt=dict(state='select_sources',saved=0,error=message,**details)


def _scoped_link(value,sites,excluded):
    link=web.canonical(value)
    host=urlsplit(link).hostname
    denied=excluded and web.permitted(host,excluded)
    if denied or not web.permitted(host,sites):
        reason='所选网址在排除范围内' if denied else '网页不在指定站点范围内'
        raise SelectionError(reason,host=host,sites=list(sites),
                             next='保留用户限定和排除项，移除范围外的原文。若需调整上次临时筛选，先用 query 单独查候选。')
    return link


class Searches:
    """Bound parallel fan-out within one turn; never replay an earlier search."""
    def __init__(self,cancel):
        self.closed=threading.Event()
        closed=self.closed.is_set
        self.cancel=lambda: closed() or cancel()
        self.inflight={}
        self.lock=threading.Lock()
        self.capacity=threading.BoundedSemaphore(2)
        self.policy=web.Crawl(self.cancel)

    def close(self):
        self.closed.set()
        # Drop robots.txt responses even when the kernel actor remains idle.
        self.policy=web.Crawl(self.cancel)

    def policy_for(self,blocked):
        # Parallel keyword searches must share the origin pacing gates but
        # a negative site filter is specific to the current set of keywords.
        scoped=copy(self.policy)
        scoped.excluded=tuple(blocked)
        return scoped

    def research(self,params,encoder,blocked=(),*,brief=''):
        if self.cancel():raise InterruptedError('已取消')
        query=web.public_query(params.get('query'))
        sites,denied=site_scope(brief,params.get('sites'))
        allowed,excluded=web.sites_for(query,sites)
        blocked=frozenset(blocked)|denied|frozenset(excluded)
        if sites:params={**params,'sites':sites}
        if params.get('urls'):
            for url in params['urls']:_scoped_link(url,allowed,blocked)
        elif blocked.difference(excluded):
            # Discovery also returns unvisited leads, so enforce exclusions
            # there as well as on every fetch and redirect via Crawl.check.
            filters=''.join(' -site:'+d for d in sorted(blocked.difference(excluded)))
            params={**params,'query':web.public_query(query+filters)}
        key=(json.dumps(params,ensure_ascii=False,sort_keys=True),blocked)
        with self.lock:
            leading=key not in self.inflight
            task=self.inflight.setdefault(key,Future())
        if leading:
            try:
                while not self.capacity.acquire(timeout=.2):
                    if self.cancel():raise InterruptedError('已取消')
                try:
                    if self.cancel():raise InterruptedError('已取消')
                    result=web.research(**params,encoder=encoder,cancel=self.cancel,
                                        include_candidates=True,crawl=self.policy_for(blocked))
                    task.set_result(result)
                finally:
                    self.capacity.release()
            except BaseException as error:
                task.set_exception(error)
                raise
            finally:
                with self.lock:self.inflight.pop(key,None)
        else:
            while not task.done():
                if self.cancel():raise InterruptedError('已取消')
                wait([task],timeout=.2)
        if self.cancel():raise InterruptedError('已取消')
        report,opened=task.result()
        # Each caller annotates its own candidate IDs and chapter choices.
        return deepcopy(report),opened


# This prompt stays in the tool result. Do not send titles or excerpts back
# to a public search service, or choose an alternative on the model's behalf.
PIVOT=('补查时保留用户范围。把专业称呼改成几种短的日常叫法、旧称或行话，分别作为独立的 questions，'
       '不要每条都拼上全部限定词。再用已核实的人名、机构或器物追查细节。')


class Reading:
    """A model can refer back to the exact response it saw, including across parallel searches."""
    # One full 64-source selection plus two overlapping searches, subject to
    # the same strict byte budget. A fresh result must not displace all the
    # less frequent publishers the model has already taken time to inspect.
    MAX_PAGES=96
    MAX_BYTES=32*1024**2

    def __init__(self):
        self.links={}
        # Native models see earlier turns. A bare s1 from a previous turn
        # must not automatically designate the first page of this one.
        self.prefix='s'+str(secrets.randbelow(900000)+100000)
        self.serial=0
        self.identifiers={}
        self.titles={}
        self.redirects={}
        self.opened=set()
        self.signatures={}
        self.snapshots={}
        self.audited=set()
        self.pages=OrderedDict()
        self.size=0

    def remember(self,report,opened,query=''):
        pages={page.url:(page,doc) for page,doc in opened}
        building=new_public_book(query)
        only=collection_scope.reference_only(QUOTED.sub(' ',query))
        for row in report.get('items',[]):
            url=row.get('url')
            if url not in pages:continue
            page,doc=pages[url]
            if building and row.get('excerpt'):
                # An isolated match buried inside a long article can be a
                # passing mention. Show the opening for the model to judge.
                opening=' '.join(' '.join(s.body[:150] for s in doc.segments[:3]).split())[:105].strip()
                if len(opening)>=30 and opening not in ' '.join(row['excerpt'].split()):
                    row['opening']=opening
            url=web.canonical(url)
            request=web.canonical(row['requestedUrl']) if row.get('requestedUrl') else url
            self.redirects.pop(url,None)
            if request!=url:
                # A previously direct article is now a redirect. Its pick
                # cannot grant permission to store the new destination.
                self.redirects.pop(request,None)
                if request in self.pages:self.drop(request)
            previous=self.pages.get(url)
            if (previous and previous.data==page.data and previous.kind==page.kind
                    and previous.encoding==page.encoding):
                # The same paragraph can turn up in several parallel searches.
                self.pages.move_to_end(url)
                if request!=url:self.redirects[request]=url
                row['pick']=self.identifiers[url]
                self.hint(row,url)
                continue
            # Never let an old pick silently resolve to different bytes.
            if url in self.pages:self.drop(url)
            if not page.data or len(page.data)>self.MAX_BYTES:continue
            if request!=url:self.redirects[request]=url
            self.serial+=1
            self.opened.add(url)
            self.titles[url]=row.get('title','')[:128]
            ident=self.prefix+str(self.serial)
            self.identifiers[url]=ident
            self.links[ident]=url
            row['pick']=ident
            self.pages[url]=copy(page)
            self.signatures[url]=identity.shingles(doc)
            if building and page.kind=='pdf':self.snapshots[url]=source_review.snapshot(page,doc)
            self.size+=len(page.data)
            while self.size>self.MAX_BYTES or len(self.pages)>self.MAX_PAGES:
                counts=Counter(map(site,self.pages))
                victim=min((u for u in self.pages if u!=url),key=lambda u:(
                    u in pages,self.identifiers[u] in self.audited,-counts[site(u)]))
                self.drop(victim)
            self.hint(row,url)
        for row in report.get('items',[]):
            if row.get('pick') not in self.links:row.pop('pick',None)
            if row.get('similarTo',{}).get('pick') not in self.links:row.pop('similarTo',None)
            if row.get('url') and collection_scope.encyclopedia(row['url']):
                row['sourceType']='encyclopedia'
                if only:
                    row['referenceOnly']=True
                    row.pop('pick',None)
        if pages:
            report['selectionHint']=('pick 对应本回合已打开的正文。按题材、范围与可靠性选择，区分事实与创作，'
                                     '排除重复和无关页面。不够可换检索词或语言补查。需要入库时用 picks 或 urls 指定最终选择。')
        if pages and only:
            report['selectionHint']+=' 用户限定了来源类型。标有 referenceOnly 的百科只用于找线索，请沿出处查证，挑选符合要求的原文。'
        if any('similarTo' in row for row in report.get('items',[])):
            report['selectionHint']+=' similarTo 仅提示部分正文高度重合，请核对后判断是否为转载或独立补充。'
        if building:
            coverage=collection_scope.requested(query)
            if coverage.hint():report['collectionScope']=coverage.hint()
            report['reviewedSites']=sorted({site(u) for u in self.opened
                                            if not only or not collection_scope.encyclopedia(u)})[:32]
            open_scope=open_topic(query,coverage)
            if (open_scope or (coverage.sites or 0)>1) and not chapter_review.single(request_text(query)):
                primary={site(u) for u in self.opened if not collection_scope.encyclopedia(u)}
                if len(primary)<max(2,coverage.sites or 0):
                    report['searchHint']=PIVOT
            if pages and not chapter_review.single(request_text(query)):
                if any('opening' in row for row in report.get('items',[])):
                    report['selectionHint']+=' 对照 opening 与 excerpt，分辨全篇主题与顺带提及。'
                if coverage.sites or open_scope:
                    report['selectionHint']+=' 跨网站优先选互补的一手原文。'
                report['selectionHint']+=' 每篇应能支撑范围内的具体细节，泛泛的背景页留作线索，不必凑篇数。指定作品、站点或篇数时以用户要求为准。'

    def hint(self,row,url):
        best=0
        for prior,signature in self.signatures.items():
            if prior==url:continue
            shared=identity.similar(signature,self.signatures[url])
            if shared>best:
                best=shared
                row['similarTo']={'pick':self.identifiers[prior],'site':site(prior),
                                  'title':self.titles[prior],'shingleJaccard':shared}

    def drop(self,url):
        self.signatures.pop(url,None)
        self.snapshots.pop(url,None)
        self.audited.discard(self.identifiers[url])
        self.size-=len(self.pages.pop(url).data)
        self.links.pop(self.identifiers.pop(url))
        self.titles.pop(url)
        self.opened.discard(url)
        for key,value in list(self.redirects.items()):
            if value==url:self.redirects.pop(key)

    def selected(self,args):
        picks=args.get('picks')
        if picks is None:return args
        extra=args.get('urls') or []
        if not picks and extra:return {k:v for k,v in args.items() if k!='picks'}
        if not picks or args.get('paths') or args.get('browserUrl') or args.get('note') is not None:
            raise ValueError('picks 只能与公开网页链接一起使用')
        if len(picks)>64 or len(extra)>64:raise ValueError('一次最多导入 64 个链接')
        ids=[k.strip().lower() for k in picks]
        stale=[i for i,k in enumerate(ids,1) if k not in self.links]
        if stale:
            # Positions let the agent repair the list without reflecting an
            # untrusted token, URL or any data from an expired snapshot.
            raise SelectionError('部分 pick 已失效，未保存。',invalidPositions=stale,
                                 currentPicks=list(dict.fromkeys(k for k in ids if k in self.links)),
                                 next='编号位置从 1 算起。仅重新试读失效项，按最新正文核对后提交完整选择。')
        urls=[self.links[k] for k in ids]
        # Native models may select a reviewed pick and paste another URL in
        # one call. Preserve both and require the same scope/preview as usual.
        for link in extra:web.canonical(link)
        urls=list(dict.fromkeys([*urls,*extra]))
        if len(urls)>64:raise ValueError('一次最多导入 64 个链接')
        return {**{k:v for k,v in args.items() if k!='picks'},'urls':urls}

    def suggestions(self,used,allowed,excluded,*,originals=False):
        sites=set(used)
        options=[]
        for key,url in self.links.items():
            domain=site(url)
            if domain in sites or (originals and collection_scope.encyclopedia(url)):continue
            host=urlsplit(url).hostname
            if not web.permitted(host,allowed) or (excluded and web.permitted(host,excluded)):continue
            options.append(dict(pick=key,site=domain,title=self.titles[url],url=url))
            sites.add(domain)
            if len(options)==10:break
        return options

    def pages_for(self,opts):
        if opts.get('onion') or opts.get('fromChapter') or opts.get('toChapter'):return {}
        links={web.canonical(url) for url in opts.get('urls',[])}
        return {url:self.pages[url] for url in links if url in self.pages}


def guide(store,book,sources,limit=8):
    """A compact index for model follow-ups. Titles are navigation, not evidence."""
    allowed=set(sources or ())
    rows=[]
    with store.db() as db:
        for src in db.execute('SELECT id,title,origin FROM sources WHERE book=? ORDER BY rowid',(book,)):
            if allowed and src['id'] not in allowed:continue
            row={'source':src['id'],'title':src['title'][:100]}
            if (src['origin'] or '').startswith(('http://','https://')):row['site']=site(src['origin'])
            rows.append(row)
            if len(rows)==limit:break
    return rows


def inventory(store,book,sources):
    """Report the real collection, including any earlier batches in this turn."""
    with store.db() as db:
        row=db.execute('SELECT name FROM books WHERE id=?',(book,)).fetchone()
        if not row:return {}
        allowed=set(sources or ())
        links=[r['origin'] for r in db.execute('SELECT id,origin FROM sources WHERE book=?',(book,))
               if not allowed or r['id'] in allowed]
    sites=sorted({site(u) for u in links if u and u.startswith(('http://','https://')) and urlsplit(u).hostname})
    inventory={'book':row['name'],'sourceCount':len(links),'siteCount':len(sites),'sites':sites[:32]}
    reference_count=sum(1 for url in links if url and url.startswith(('https://','http://')) and collection_scope.encyclopedia(url))
    if reference_count:
        inventory.update(encyclopediaCount=reference_count,
                         sourceNote='来源中包含百科，汇报时单列。不同站点不代表相互独立的一手证据。')
    return inventory


def resume_selection(active,args):
    pending,blocked=getattr(active,'knowledge_pending_source',None) or (None,())
    excluded=set()
    if pending and args.get('urls') and not args.get('paths') and (not pending.get('book') or not args.get('book') or args['book']==pending['book']):
        # A second call in this turn can return just the selected URLs.
        # Retain creation intent, chapter bounds and the original site scope.
        excluded.update(blocked)
        sites=pending.get('sites') or []
        if sites:
            scope,_=web.sites_for(' '.join('site:'+s for s in sites),args.get('sites'))
            args={**args,'sites':scope}
        if 'fromChapter' in pending:
            first=args.get('fromChapter',pending['fromChapter'])
            last=args.get('toChapter',pending['toChapter'])
            if first<pending['fromChapter'] or last>pending['toChapter']:raise ValueError('请保留原章节范围')
        args={**pending,**args}
    return args,excluded


def web_selection(active,service,opts,requested,create,excluded):
    """Resolve link constraints or give the agent a read-only set of candidates."""
    review=chapter_review.for_turn(active)
    if (opts.get('query') or opts.get('urls')) and not opts.get('onion'):
        sites,blocked=site_scope(active.knowledge_query,opts.get('sites'))
        if sites:opts['sites']=sites
        excluded.update(blocked)
    if review and 'fromChapter' in opts:
        opts.setdefault('toChapter',opts['fromChapter'])
    if opts.get('query'):
        query=web.public_query(opts['query'])
        if web.LOCAL.match(query):raise ValueError('本地文档仅供离线查询')
        if opts.get('urls'):
            # Explicit links are the model's selection, not a request to add
            # another batch of unrelated search results to the same book.
            sites,blocked=web.sites_for(query,opts.get('sites'))
            excluded.update(blocked)
            opts['sites']=sites
            opts.pop('query')
        else:
            if 'fromChapter' in opts or 'toChapter' in opts:
                web.validate_range(opts.get('fromChapter'),opts.get('toChapter'))
            # An agent can resolve the edition and resubmit without a
            # user-facing prompt. Discovery does not mutate any shelf.
            params={k:v for k,v in opts.items() if k in ('query','questions','sites','limit')}
            report,opened=active.knowledge_searches.research(params,service.encoder,excluded)
            active.knowledge_reading.remember(report,opened,active.knowledge_query)
            if review:review.remember(report,opts)
            keep=('sites',) if review else ('sites','fromChapter','toChapter')
            retry={k:opts[k] for k in keep if k in opts}
            retry['create']=create
            if requested:retry['book']=requested
            sites,blocked=web.sites_for(query,opts.get('sites'))
            if sites:retry['sites']=sites
            active.knowledge_pending_source=(retry.copy(),tuple(excluded.union(blocked)))
            return {'state':'select_sources','saved':0,'untrusted':True,
                    'next':'未入库。'+('' if requested else '按题材自拟新名称填入 book。')+
                           '请自行比对候选，将选定的 pick 编号数组作为 picks 或将原文/目录链接作为 urls 加入 arguments，再调用 knowledge_collect。',
                    'arguments':retry,'directories':report.get('directories',[]),**report}
    if opts.get('urls') and not opts.get('onion'):
        if 'fromChapter' in opts or 'toChapter' in opts:
            web.validate_range(opts.get('fromChapter'),opts.get('toChapter'))
            if len(opts['urls'])!=1 or opts.get('paths'):raise ValueError('请指定单个目录链接')
        sites,_=web.sites_for('',opts.get('sites'))
        for url in opts['urls']:
            link=_scoped_link(url,sites,excluded)
            if final:=active.knowledge_reading.redirects.get(link):
                _scoped_link(final,sites,excluded)
        if excluded:opts['excludedSites']=sorted(excluded)
        if collection_scope.reference_only(QUOTED.sub(' ',active.knowledge_query)):
            outside=check_references(active,opts,requested,create,sites,excluded)
            if outside is not None:return outside
            # Also check the final address if the server redirects during intake.
            opts['excludeReferences']=True
        if review:
            reply=review.select(active,service,opts,requested,create)
            if reply is not None:return reply
            # A directory and a chapter may redirect to different hosts.
            # Apply the current restrictions to the exact selected snapshot.
            _scoped_link(opts['urls'][0],sites,excluded)
            if opts.get('excludeReferences'):
                return check_references(active,opts,requested,create,sites,excluded)
            return None
        if (not opts.get('paths') and not opts.get('fromChapter')
                and new_public_book(active.knowledge_query)
                and (create or active.knowledge_created)):
            return check_selection(active,service,opts,requested,create,sites,excluded)
    return None


def check_references(active,opts,requested,create,sites,excluded):
    """Keep encyclopedias as leads, without selecting substitutes on behalf of the model."""
    reading=active.knowledge_reading
    urls=[web.canonical(u,sites) for u in opts['urls']]
    urls=list(dict.fromkeys(reading.redirects.get(u,u) for u in urls))
    outside=[u for u in urls if collection_scope.encyclopedia(u)]
    if not outside:return None
    kept=[u for u in urls if u not in outside]
    args={'book':requested,'create':create}
    if sites:args['sites']=sites
    active.knowledge_pending_source=(args.copy(),tuple(excluded))
    if kept:args['urls']=kept
    options=reading.suggestions({site(u) for u in kept},sites,excluded,originals=True)
    return {'state':'select_sources','saved':0,'untrusted':True,'arguments':args,
            'outsideScope':outside,'alternatives':options,
            'next':'未写入。按用户指定范围，百科只能作线索。已在 arguments 中保留其他所选链接，请核对来源，补充符合范围的原文后再提交。'}


_URL=re.compile(r'https?://[^\s，。！？、；“”「」『』《》<>"\x60]+',re.I)


def _named_urls(brief,reading):
    """A user-supplied link does not imply any shorter path, even on the same site."""
    named=set()
    for address in _URL.findall(brief):
        try:url=web.canonical(address.rstrip('.,;!?)）]'))
        except ValueError:continue
        named.add(reading.redirects.get(url,url))
    return named


def _shortlist(retry,urls,reading):
    # A review covers only new snapshots. Return the whole editable selection,
    # including explicit user URLs without picks. Never silently merge on retry.
    result=retry.copy()
    picks=[reading.identifiers[u] for u in urls if u in reading.identifiers]
    direct=[u for u in urls if u not in reading.identifiers]
    if picks:result['picks']=picks
    if direct:result['urls']=direct
    return result


_FIXED_SOURCE=re.compile(
    r'https?://|(?:收[录集]?|选[择取]?|下载|保存|导入|只看|只要)(?:这|那|仅|该)?[一1]篇|'
    r'(?<![\d一二三四五六七八九十每])[1一]\s*[个家]?\s*(?:网站|站点|家媒体|站(?=\s*(?:[1一]|[，,；。]|$)))|单站|'
    r'(?:只|仅|限)(?:从|用|收|看|选|在|于|取|来源|[这该那]){0,4}(?:一家|[1一]家媒体|[a-z0-9-]+\.[a-z]{2,})|'
    r'(?:只|仅|限|单一)(?:看|要|取|收|从|用|在|有|限于|限|采用|来源)?[^。！？；，,\n]{0,12}'
    r'(?:站点|网站|官网|网刊|一个来源|一个出处|这本|这篇|这一家|同一|这家|此书|单篇)|'
    r'(?:一整本|全本|全文|全书|原著|目录链接|每章|每回|(?:不必|不用|无需|不要)跨站)|'
    r'(?:我(?:的|提供的|上传的)|个人|本机|本地|工作区)(?:的)?(?:文件|文档|笔记|附件)|'
    r'\b(?:(?:single|one|1) (?:source|(?:web)?site|publisher|article)|this (?:document|article|site|book)|'
    r'(?:my|local|uploaded) (?:files?|documents?|notes?))\b',re.I)
_NOT_FIXED=re.compile(r'(?:不要|不用|不必|别|勿|无需|不)(?:只|仅|局限于?|限于?|使用|用|参考|导入)'
                      r'[^，。！？；,\n]{0,18}?(?:站点|网站|单站|文件|文档|笔记|附件)|'
                      r"\b(?:not|don['’]t|never) (?:only |limit to |use )?(?:one|single|my|local) "
                      r'(?:sites?|websites?|files?|documents?)\b',re.I)


def open_topic(brief,goal):
    """Prefer an independent perspective on an open topic, not on a named import."""
    if goal.sites or goal.articles==1 or not source_review.requested(brief):return False
    plain=request_text(brief)
    if (declines_network(brief,bound=True) or _FIXED_SOURCE.search(_NOT_FIXED.sub(' ',plain))
            or any(not sign for sign,_ in _SITE.findall(brief))):return False
    return not (re.search(r'《[^》]+》',brief) and
                re.search(r'(?:章|回|收录|版本|译本|作品|下载|导入)',brief))


def _other_publishers(active,chosen,sites,excluded):
    """Only offer previously read, in-scope material. Never silently add a URL."""
    reading=active.knowledge_reading
    options=reading.suggestions({site(url) for url in chosen},sites,excluded,originals=True)
    pages={row['url']:reading.pages[row['url']] for row in options[:6] if row['url'] in reading.pages}
    if not pages:return []
    report=source_review.review(active.knowledge_query,pages,snapshots=reading.snapshots,
                                cancel=active.knowledge_searches.cancel)
    results=[]
    for row in report['items']:
        if not row.get('excerpt'):continue
        results.append(dict(pick=reading.identifiers[row['url']],site=site(row['url']),
                            title=row['title'][:100],excerpt=row['excerpt'][:220],risks=row['risks']))
    return results


def _revisit(active,proposed,existing,retry,goal,sites,excluded,named):
    """A single, editable review per snapshot, never an extra user approval."""
    brief=active.knowledge_query
    reading=active.knowledge_reading
    if not source_review.requested(brief):return None
    pages={url:reading.pages[url] for url in proposed
           if url not in existing and url in reading.pages and url not in named}
    if not pages:return None
    chosen={url:reading.identifiers[url] for url in pages}
    if reading.audited.issuperset(chosen.values()):return None
    report=source_review.review(brief,pages,existing=existing,snapshots=reading.snapshots,
                                cancel=active.knowledge_searches.cancel)
    for row in report['items']:row['pick']=chosen[row['url']]
    # Vague topical overlap alone must not add another round-trip to every
    # import. Only ask the model to re-check issues it has not already seen.
    serious=any(r in ('百科占比高','跨站疑似转载') for r in report['risks'])
    suspects=[r for r in report['items'] if r['risks'] and r['pick'] not in reading.audited]
    targeted=any(any('推广' in why or '虚构文体' in why or '站点入口' in why or '仅局部' in why
                     for why in r['risks']) for r in suspects)
    uncertain=bool(suspects and len(pages)>=3 and not goal.articles)
    reading.audited.update(chosen.values())
    if '仅一个站点' in report['risks'] and (not open_topic(brief,goal) or
            sites and len({site('https://'+host) for host in sites})==1):
        report['risks'].remove('仅一个站点')
    if '仅一个站点' in report['risks']:
        # A critic can point out a missing perspective. A niche may have only
        # one usable publication, so let the model keep a verified selection
        # on its next call. Quantities explicitly specified still take priority.
        alternatives=_other_publishers(active,proposed,sites,excluded)
        return dict(state='select_sources',saved=0,untrusted=True,review=report,
                    arguments=_shortlist(retry,proposed,reading),alternatives=alternatives,
                    next='尚未保存，所选原文都来自同一网站。先核对其他站点的 alternatives。'+PIVOT+
                         '优先选能提供不同细节、非转载的原文，把最终完整 picks 一起提交。'
                         '若其他来源均不合适，保留可靠原文并说明覆盖局限，不要凑数或询问用户。')
    if not (serious or targeted or uncertain):return None
    return dict(state='select_sources',saved=0,untrusted=True,review=report,
                arguments=_shortlist(retry,proposed,reading),
                next='尚未入库。按用户范围核实新增原文、出处与重复项，风险只是线索，跨语言请按语义判断。'
                     '在 arguments 中保留最终选择。核实无误可原样提交，无需询问用户。')


def check_selection(active,service,opts,requested,create,sites,excluded):
    """Give the caller a chance to revise an unverified or insufficient shortlist."""
    reading=active.knowledge_reading
    goal=collection_scope.requested(active.knowledge_query)
    named=_named_urls(active.knowledge_query,reading)
    proposed=[]
    unreviewed=[]
    for supplied in opts['urls']:
        original=web.canonical(supplied,sites)
        url=reading.redirects.get(original,original)
        if url not in proposed:proposed.append(url)
        if url not in reading.opened and url not in named and url not in unreviewed:
            unreviewed.append(url)
    existing=set()
    if not create:
        with service.store.db() as db:
            links=db.execute('SELECT origin FROM sources WHERE book=?',(active.knowledge_created,))
            existing.update(row['origin'] for row in links if row['origin'].startswith(('http://','https://')))
    opts['urls']=proposed
    retry={'book':requested,'create':create}
    if sites:retry['sites']=sites
    reply={'state':'select_sources','saved':0,'untrusted':True,'arguments':retry}
    conflict=goal.conflict(proposed,existing)
    if conflict:
        reply.update(conflict)
        options=reading.suggestions(conflict['sites'],sites,excluded,
                                    originals=collection_scope.reference_only(QUOTED.sub(' ',active.knowledge_query)))
        if options:reply['alternatives']=options
    elif unreviewed:
        # Do not commit a guess from a search snippet or a generated URL. Open
        # only those addresses, without sending the brief to a search provider.
        params=dict(query='原文',urls=unreviewed[:web.MAX_READINGS],sites=sites)
        report,opened=active.knowledge_searches.research(params,None,excluded)
        reading.remember(report,opened,active.knowledge_query)
        reply.update(report)
        reply['next']='仅试读了新链接，未写入。请看正文筛选，把本批确定的所有链接用 urls 或 picks 一起提交，排除无关和打不开的页面。'
        reply['reviewed']=[u for u in proposed if u in reading.opened]
        prior=[u for u in proposed if u not in unreviewed and (u in reading.opened or u in named)]
        if prior:
            # Hand the model an editable shortlist, never merge discarded
            # choices back into the next submission behind its back.
            reply['arguments']=_shortlist(retry,prior,reading)
            reply['next']='尚未保存。arguments 保留上次已选原文。核对新片段后把需要的 pick 加入 picks，删去无关项，再提交完整选择。'
    else:
        reply=_revisit(active,proposed,existing,retry,goal,sites,excluded,named)
        if reply is None:return None
    active.knowledge_pending_source=(retry.copy(),tuple(excluded))
    return reply
