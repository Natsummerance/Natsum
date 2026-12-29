"""Turn-local reading and explicit selection for a single requested chapter."""
import re

from . import web
from .collection_scope import request_text

# Enforce explicit "only one" instructions. The model decides which chapter.
ONE = re.compile(
    r'(?<!不要)(?<!不)(?<!别)(?:只|仅|僅|单独|單獨)(?:要|把|将|將|需|想|帮我|幫我|请|請|保存|收[录錄集]?|下[载載]|'
    r'[导導]入|添加|加到|存入|保留|提取|选择|選擇|选|選|取|\s){0,8}'
    r'(?:[这這那该該][一1]?|(?:对应的|對應的|相关的|相關的)?[一1单單])[个個]?(?:章[节節]?|回|篇)'
    r'(?![目次复覆答和与與至到、]|以及)|'
    r'(?<!not )\b(?:only|just)\s+(?:(?:save|collect|import|add|download|the|a|matching|relevant)\s+){0,5}'
    r'(?:this|that|one|single)\s+chapter\b(?!\s+(?:and|through|to)\b)', re.I)


def single(brief):
    """An article quota for one category does not limit the entire collection."""
    match=ONE.search(brief)
    if not match:return False
    if not match[0].endswith('篇'):return True
    before=brief[max(0,match.start()-28):match.start()]
    after=brief[match.end():match.end()+64]
    return not (re.search(r'每(?:个|一)?(?:网站|站点|来源|站|家|类|组|人|项|主题|题材|角度)[^。；!！?？\n]{0,12}$',before)
                or re.search(r'(?:其余|剩下|另外)(?:的|都|请)?(?:收|选|[用为]|[一二两三四五六七八九十\d]+[篇份])|'
                             r'(?:另收|另选|还要|再收|再选|和|与|、|以及|及|加上|再加)\s*[一二两三四五六七八九十\d]+[篇份]',after))


class Review:
    """Keep previews out of the library. Serialize final selection under knowledge_lock."""
    def __init__(self):
        self.chapters={}
        self.submitted=None

    def remember(self, report, args):
        pages=[(row['url'],row['pick']) for row in report.get('items',[]) if row.get('excerpt') and row.get('pick')]
        first=args.get('fromChapter')
        if (first and first==args.get('toChapter',first) and len(pages)==1 and len(args.get('urls',[]))==1):
            self.chapters[web.canonical(args['urls'][0]), first]=pages[0]
        return pages

    def select(self, active, service, opts, requested, create):
        urls=opts['urls']
        first=opts.get('fromChapter')
        if len(urls)!=1 or opts.get('paths') or first!=opts.get('toChapter'):
            raise ValueError('只收一章。用 web_research 查看目录和试读，确定后再提交一章。')
        link=web.canonical(urls[0],opts.get('sites') or ())
        reading=active.knowledge_reading
        if first:
            chosen,pick=self.chapters.get((link,first),(None,None))
        else:
            chosen=reading.redirects.get(link,link)
            pick=reading.identifiers.get(chosen)
        if self.submitted:
            old,job_id=self.submitted
            job=service.job(job_id)
            if job['state'] in ('waiting','running','completed') or job['detail']['items']:
                if old!=chosen:raise ValueError('本次指定的一章已提交。请用 web_research 试读其他页面。')
                return {'state':job['state'],'job':job_id,'items':job['detail']['items'],
                        'alreadySubmitted':True,'saved':0}
        if pick and reading.identifiers.get(chosen)==pick and chosen in reading.pages:
            # Use the exact page inspected by the model, even if the directory
            # has since changed order or added a different edition.
            opts.pop('fromChapter',None)
            opts.pop('toChapter',None)
            opts['urls']=[chosen]
            return None
        params={k:opts[k] for k in ('urls','sites','fromChapter','toChapter') if k in opts}
        # This is a direct read, not a topical search. Pin the exact bytes and
        # final URL through the same mechanism used for all other selections.
        report,opened=active.knowledge_searches.research({'query':'原文',**params},None,opts.get('excludedSites',()))
        reading.remember(report,opened,active.knowledge_query)
        pages=self.remember(report,params)
        retry={'book':requested,'create':create}
        if opts.get('sites'):retry['sites']=opts['sites']
        if len(pages)==1:retry.update(urls=[pages[0][0]],picks=[pages[0][1]])
        active.knowledge_pending_source=({k:v for k,v in retry.items() if k not in ('urls','picks')},
                                         tuple(opts.get('excludedSites',())))
        return {'state':'select_sources','saved':0,
                'next':('仅试读，尚未保存。核对回目与原文，符合要求才提交 arguments。' if pages else
                        '未取得可保存的正文，请更换链接。')+
                       '需要换章时用 web_research 加目录 urls 和 fromChapter 试读。',
                'arguments':retry,**report}

def for_turn(active):
    # Some native sessions receive the user message after the MCP tools are bound.
    text=active.knowledge_query
    previous=getattr(active,'knowledge_review',None)
    if previous is None or previous[0]!=text:
        active.knowledge_review=(text,Review() if single(request_text(text)) else None)
    return active.knowledge_review[1]
