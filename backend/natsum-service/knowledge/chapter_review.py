"""Turn-local reading and explicit selection for a single requested chapter."""
import re

from . import web

# Enforce explicit "only one" instructions. The model decides which chapter.
ONE = re.compile(
    r'(?:只|仅|僅|单独|單獨)(?:要|把|将|將|需|想|帮我|幫我|请|請|保存|收[录錄集]?|下[载載]|'
    r'[导導]入|添加|加到|存入|保留|提取|选|選|取|\s){0,8}'
    r'(?:[这這那该該][一1]?|(?:对应的|對應的|相关的|相關的)?[一1单單])[个個]?(?:章[节節]?|回|篇)'
    r'(?![目次复覆答和与與至到、]|以及)|'
    r'\b(?:only|just)\s+(?:(?:save|collect|import|add|download|the|a|matching|relevant)\s+){0,5}'
    r'(?:this|that|one|single)\s+chapter\b(?!\s+(?:and|through|to)\b)', re.I)


class Review:
    """Keep previews out of the library. Serialize final selection under knowledge_lock."""
    def __init__(self):
        self.opened=set()
        self.chapters={}
        self.submitted=None

    def remember(self, report, args):
        pages=[row['url'] for row in report.get('items',[]) if row.get('excerpt')]
        pages.extend(row['url'] for row in report.get('leads',[])
                     if row.get('evidence')=='preview' and row.get('preview'))
        self.opened.update(pages)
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
        chosen=self.chapters.get((link,first)) if first else link
        if self.submitted:
            old,job_id=self.submitted
            job=service.job(job_id)
            if job['state'] in ('waiting','running','completed') or job['detail']['items']:
                if old!=chosen:raise ValueError('本次指定的一章已提交。请用 web_research 试读其他页面。')
                return {'state':job['state'],'job':job_id,'items':job['detail']['items'],'alreadySubmitted':True}
        if chosen in self.opened:
            # Use the exact page inspected by the model, even if the directory
            # has since changed order or added a different edition.
            opts.pop('fromChapter',None)
            opts.pop('toChapter',None)
            opts['urls']=[chosen]
            return None
        cancel=active.cancelled.is_set
        params={k:opts[k] for k in ('urls','sites','fromChapter','toChapter') if k in opts}
        # The query here never leaves the machine. Only the supplied link is opened.
        report,_=web.research('章节原文',**params,encoder=service.encoder,cancel=cancel,include_candidates=True,
                              crawl=web.Crawl(cancel,excluded=opts.get('excludedSites',())))
        pages=self.remember(report,params)
        retry={'book':requested,'create':create}
        if opts.get('sites'):retry['sites']=opts['sites']
        if len(pages)==1:retry['urls']=pages
        active.knowledge_pending_source=({k:v for k,v in retry.items() if k!='urls'},tuple(opts.get('excludedSites',())))
        return {'state':'select_sources','saved':0,
                'next':'仅试读，尚未保存。核对回目与原文。符合要求才用正文链接再次调用 knowledge_collect。'
                       '需要换章时用 web_research 加目录 urls 和 fromChapter 试读。',
                'arguments':retry,**report}

def for_turn(active):
    # Some native sessions receive the user message after the MCP tools are bound.
    text=active.knowledge_query
    previous=getattr(active,'knowledge_review',None)
    if previous is None or previous[0]!=text:
        active.knowledge_review=(text,Review() if ONE.search(text) else None)
    return active.knowledge_review[1]
