"""Scoped reading for writing, comparison and application. No model or network calls here."""
from __future__ import annotations

from heapq import heappush, heapreplace
import json
import re

from .chapter import NUMS, number
from . import corpus, retrieval, terminology, transfer

EXPLORE='explore'
MAX_DRAFT=16384
_WINDOW=5
_TRANSFER=re.compile(
    r'仿(?:写|作|照|效|其|着)|效仿|模仿|沿用.{0,35}?(?:笔法|风格)|像.{1,20}那样写|'
    r'笔触|遣词|文学手法|写作技法|文风|叙事手法|行文|语感|写作风格|'
    r'(?:照|用|按|学|借鉴|参考|延续|延用|还原|复现|保留|接近).{0,35}?(?:风格|口吻|笔法|写法|章法|措辞|句法|腔调|语气)|'
    r'\b(?:pastich[e]|imitate|in the style of|emulate|stylistic|authorial voice|match .{0,28}style)\b',re.I)
_EXPAND=re.compile(
    r'应用到|运用到|实际运用|如何应用|迁移到|举一反三|拓展|扩展研究|拓宽|研究空白|'
    r'知识迁移|跨(?:学科|领域|章节|来源)|借鉴到|推演|反例|可验证|待验证|如何验证|证据缺口|'
    r'有何异同|对照分析|对比|比较.{0,16}(?:差异|区别|异同|原理|方法)|'
    r'\b(?:contrast|compare|transfer to|apply (?:it|these|to)|research gaps?|hypothes[ie]s|'
    r'counterexamples?|generalize|cross[- ]disciplinary)\b',re.I)
# Strip quoted names and examples before matching. A scope requires an
# explicit restriction, not just a chapter number in the writing prompt.
_BOUND=(r'(?<!不)(?<!别)(?<!不要)(?<!并非)(?<!不只)(?<!不仅)(?:只|仅|限)'
        r'(?:可|能|用|使用|看|读|阅读|取|限|依据|参考|根据|从|于|查阅|分析|定为|定在|定|在){0,5}\s*'
        r'(?:(?:本|该|此|这本|这部|这份|所选)?(?:书籍?|作品|小说|原著|原文|文档|材料|资料库?|语料库|知识库))?'
        r'(?:中|里)?\s*的?\s*')
_NUM=rf'([{NUMS}]{{1,8}})'
_FIRST=re.compile(_BOUND+r'前\s*'+_NUM+r'\s*[回章节](?![及和与、])')
_SLICE=re.compile(_BOUND+r'第?\s*'+_NUM+r'\s*(?:[回章节]?\s*[-–—至到~～]\s*第?\s*'+_NUM+
                  r'\s*[回章节]|[回章节](?!\s*[-–—至到~～及和与、]))')
_EN_ONLY=r'(?<!not )(?<!never )\bonly\s+(?:(?:read|use|consider|consult|reference)\s+)?(?:the\s+)?'
_EN_NUM=r'(\d{1,6}|[a-z]{1,12}(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?)'
_EN_FIRST=re.compile(_EN_ONLY+r'first\s+'+_EN_NUM+r'\s+chapters?\b',re.I)
_EN_SLICE=re.compile(_EN_ONLY+r'chapters?\s+'+_EN_NUM+r'\b(?:\s*(?:to\b|through\b|[-–—])\s*'
                     r'(?:chapters?\s+)?'+_EN_NUM+r'\b)?(?!\s*(?:to\b|through\b|[-–—]|and\s+(?:chapter|\d)|,\s*\d))',re.I)


def chapter_scope(brief):
    """Only explicit, singular reading limits are operative. Never infer from a chapter mention."""
    text=retrieval.normal(retrieval.QUOTED.sub(' ',brief)).translate(retrieval.HAN_FOLD)
    spans=[]
    for pattern in (_FIRST,_SLICE,_EN_FIRST,_EN_SLICE):
        for match in pattern.finditer(text):
            first=number(match[1].lower())
            if not first:continue
            if len(match.groups())==1:lo,hi=1,first
            else:lo,hi=first,number(match[2].lower()) if match[2] else first
            if hi and hi>=lo:spans.append((lo,hi))
    return spans[0] if len(set(spans))==1 else None


def reading_scope(brief,selection):
    """Intersect a one-turn limit with the persisted desktop selection."""
    scope=chapter_scope(brief)
    if not selection or not ('start' in selection or 'end' in selection):return scope
    lo=selection.get('start',0)
    hi=selection.get('end',2**31-1)
    if scope:lo,hi=max(lo,scope[0]),min(hi,scope[1])
    if hi<lo:raise ValueError('本轮章节范围和会话选择不相交')
    return lo,hi


def range_label(bounds):
    lo,hi=bounds
    if hi==2**31-1:return f'第 {lo} 章起'
    return f'第 {lo}–{hi} 章' if lo else f'截至第 {hi} 章'


def restrict(bounds,opts):
    if not bounds:return opts
    lo,hi=bounds
    start,end=opts.get('start',lo),opts.get('end',hi)
    if type(start)!=int or type(end)!=int or start<0 or end<0 or min(hi,end)<max(lo,start):
        raise ValueError('超出用户指定的章节范围')
    return {**opts,'start':max(lo,start),'end':min(hi,end)}


def inside(item,bounds):
    if not bounds:return True
    number=item.get('chapter')
    if number is None:number=item.get('section')
    return number is not None and bounds[0]<=number<=bounds[1]


def contiguous(result,bounds,same_section=False):
    """Prevent a neighbour read from leaking the next chapter or another JSONL record."""
    focus=next((r for r in result['items'] if r['seq']==result['focus']),None)
    if not focus or not inside(focus,bounds):raise ValueError('超出用户指定的章节范围')
    rows=[r for r in result['items'] if inside(r,bounds) and
          (not same_section or r['section']==focus['section'])]
    return {**result,'items':rows}


def _terms_for_probe(draft):
    # Keep original words and scripts. Extract several independent, contiguous
    # phrases to search in *this* corpus, never on the public web.
    words=[]
    for part in re.split(r'[\n。！？!?；;，,]+',draft):
        if len(part.strip())<6:continue
        n=24 if retrieval.CJK.search(part) else 64
        for pos in range(0,len(part),n):
            phrase=part[pos:pos+n].strip()
            if len(phrase)>=6:words.append(phrase)
    return retrieval._even(list(dict.fromkeys(words)),6)


def _grams(text):
    from .craft import keys
    parts=keys(text)
    return {tuple(parts[i:i+_WINDOW]) for i in range(len(parts)-_WINDOW+1)}


def _shortlist(rows,known,grams,cancel,limit=96):
    """Keep matching windows with both ends even when a chunk owns just one unit."""
    from .craft import keys
    from .store import quote
    recent=[]
    previous=None
    best=[]
    seen=count=0
    for row in rows:
        if cancel and cancel():raise InterruptedError('已取消')
        seen+=1
        if previous is None or (previous['source']!=row['source'] or previous['seq']+1!=row['seq']
                or previous['section']!=row['section'] or previous['chapter']!=row['chapter']):
            recent=[]
        previous=row
        units=keys(row['body'])
        if not units:
            recent=[]
            continue
        prefix=[unit for unit,_ in recent]
        text=prefix+units
        left=len(prefix)
        shared=set()
        for i in range(len(text)-_WINDOW+1):
            gram=tuple(text[i:i+_WINDOW])
            if gram in grams:
                shared.add(gram)
                left=min(i,left)
        if shared:
            group={part['cid']:part for _,part in recent[left:]}
            group[row['cid']]=row
            extra=[quote(v) for cid,v in group.items() if cid not in known]
            if extra:
                count+=1
                entry=(len(shared),seen,extra)
                if len(best)<limit:heappush(best,entry)
                elif len(shared)>best[0][0]:heapreplace(best,entry)
        recent=(recent+[(u,row) for u in units[1-_WINDOW:]])[1-_WINDOW:]
    saved={r['cid']:r for _,_,group in sorted(best,reverse=True) for r in group}
    return list(saved.values()),dict(mode='passages',inspected=seen,candidates=count,
                                    truncated=count>len(best),window=_WINDOW)


def _extra_hits(store,status,book,text,limit,scope):
    """Report coverage of follow-ups as well as the initial search."""
    found=store.search(book,text,mode='answer',limit=limit,neural=False,**scope)
    for key in ('partial','degraded','indexPending'):
        if found.get(key):status[key]=True
    for key in ('busy','missing'):
        if found.get('corpus',{}).get(key):status[key]=True
    return found['items']


def _checks(store,book,draft,scope,sampled,status=None):
    """Look for draft echoes without changing the distribution of the style sample."""
    from .store import COLUMNS,scope as selected
    if status is None:status={}
    cancel=scope.get('cancel')
    known={r['cid'] for r in sampled}
    grams=_grams(draft)
    if not grams:return [],{'mode':'sample','inspected':len(known)}
    with store.db() as db:
        db.execute('BEGIN')
        ids=selected(db,book,scope.get('sources') or [])
        clause='s.book=?'
        args=[book]
        if ids:
            clause+=' AND s.id IN ('+','.join('?'*len(ids))+')'
            args+=ids
        size,packs=db.execute('SELECT sum(s.chars),count(p.pack) FROM sources s LEFT JOIN corpus_packs p '
                              'ON p.source=s.id WHERE '+clause,args).fetchone()
        if (not packs and size and size<=3_000_000 and scope.get('section_start') is None and
                scope.get('section_end') is None):
            where,params=retrieval._where(book,ids,scope.get('start'),scope.get('end'))
            rows=db.execute('SELECT '+COLUMNS+' FROM chunks c JOIN sources s ON c.source=s.id WHERE '+
                            where+' ORDER BY c.source,c.seq',params)
            return _shortlist(rows,known,grams,cancel)
    # A draft never causes a full scan of an unbounded collection.
    candidates={}
    probes={}
    for phrase in _terms_for_probe(draft):
        if cancel and cancel():raise InterruptedError('已取消')
        for r in _extra_hits(store,status,book,phrase,6,scope):
            probes[r['cid']]=r
    # A lead-in of a few words may be below the search threshold. Read
    # neighbours of actual hits only, never across source/section boundaries.
    for cid,row in probes.items():
        if cancel and cancel():raise InterruptedError('已取消')
        if cid not in known:candidates[cid]=row
        if not grams.intersection(_grams(row['body'])):continue
        try:
            page=store.read(cid,book=book,source=row['source'],sources=scope.get('sources'),before=1,after=1)
        except corpus.ShardUnavailable as exc:
            exc.mark(status)
            continue
        for item in page['items']:
            if (item['cid'] not in known and item['section']==row['section'] and
                    item.get('chapter')==row.get('chapter')):
                candidates[item['cid']]=item
    return list(candidates.values()),{'mode':'indexed','inspected':len(known)+len(candidates)}


def _refine(store,book,query,options,items,sample,status):
    from . import synthesis
    limit=min(8,options.get('limit',8))
    kwargs=dict(samples=sample if items or not query.strip() else (),questions=options.get('questions') or (),
                limit=limit,cancel=options.get('cancel'))
    review=synthesis.analyze(query,items,**kwargs)
    # A bounded second local pass can locate the original context for a
    # connection that was only suggested by the structural sample. No new
    # hypothesis is treated as an established link.
    seeds=[q for q in review['followUps'] if q['kind']!='check' and q.get('cids')][:2]
    seen={r['cid'] for r in items}
    extra=[]
    scope={k:v for k,v in options.items() if k in ('sources','start','end','section_start','section_end','cancel')}
    for seed in seeds:
        text=seed['query']
        if not text or len(text)>220:continue
        rows=_extra_hits(store,status,book,text,5,scope)
        terms=set(retrieval.query_terms(text))
        for row in rows:
            if row['cid'] in seen or not terms:continue
            common=set(retrieval.terms(row['body']))&terms
            if len(common)<min(2,len(terms)):continue
            seen.add(row['cid'])
            extra.append(row)
    if extra:
        follow=synthesis.analyze(query,items,**{**kwargs,'samples':[*extra,*sample]})
        if len(follow['evidence'])>=len(review['evidence']):review=follow
    review['coverage'].update(probes=len(seeds),newPassages=len(extra))
    return review


def citations(result):
    """Trust store-created reference fields only, never parse text as a citation."""
    yield from result.get('synthesis',{}).get('evidence',[])
    for item in result.get('items',[]):
        yield from item.get('quoteSpan',{}).get('parts',())
    profile=result.get('craft',{})
    for group in [*profile.get('dimensions',()),profile.get('overlap',{}),profile.get('sequences',{})]:
        for row in group.get('examples') or group.get('matches') or ():
            for key in ('ref','endRef'):
                ref=row.get(key)
                if ref:yield dict(ref=ref,cid=ref.removeprefix('#natsum-source-'))


_COMPOSE=re.compile(
    r'仿[写作]|续写|另写|仿照.{0,36}写|写(?:一|个|首|篇|段|出|成|短|部)|'
    r'(?:创作|改写|撰写|试写|起草|润色)(?![风手技经背特过])|'
    r'\b(?:draft|compose|rewrite|write|rework|revise)\b',re.I)
_SKIP_REVIEW=re.compile(
    r'(?:不(?:要|必|用|许|得|能|准)?|禁止|无需|别|勿|拒绝|暂缓)'
    r'(?:(?:再|继续|帮我|动手|直接|实际|你来)?(?:[仿续试改]?写|仿作|创作|润色)|'
    r'[^，。！？\n]{0,9}(?:工具|调用|校对|试稿|草稿|检[查索]|复核))|'
    r'如何(?:模仿|写|创作)|只(?:需|要)?(?:分析|解释|比较)|'
    r"\b(?:no|without|do not|don['’]t|never|skip|how to)\b[^.?!,\n]{0,28}\b(?:tools?|write|writing|draft|compose|review|rewrite|calls?)\b",re.I)


_VERSE=re.compile(r'(?:写|作|首|篇|段|填|仿|题|读|的|体|文|体裁|体制|五言|七言|古|律|叙事|现代|自由|组|短|长|韵)[^。！？\n]{0,6}(?:诗|詩|绝句|絕句)|填词|词牌|诗歌|诗作|\b(?:poems?|poetry|verse|sonnet|haiku)\b',re.I)
_STORY=re.compile(r'小说|人物|剧情|对话|对白|故事|伏笔|悬念|散文体小说|剧本|小説|話本|小說|\b(?:fiction|story|stories|storytelling|drama|dialogue|novel|screenplay)\b',re.I)


def scene_review(query,draft):
    if (not query or not _STORY.search(query) or _VERSE.search(query) or _SKIP_REVIEW.search(query)
            or not (_COMPOSE.search(query) or _TRANSFER.search(query))):
        return None
    from .revision import scene_cues
    cues=scene_cues(draft)
    check='保留草稿中自然的对白、动作和含蓄处。按场景核对人物所知、物件所在和下一步动作能否衔接。'
    if 'chronology' in cues:check+='区分说话当时、叙述当下和约定时间，核实跨日后相对日期的指向。'
    if 'measurements' in cues:check+='核对实体的尺度、数量和动作是否相容。'
    if re.search(r'留白|言外|含蓄|暗示|隐约|不[要可必]?(?:直说|说破|点明|明说|写明)|subtext|implicit|unsaid',query,re.I):
        check+='核对结尾是否又解释了动作已能传达的意思，保留读者自己发现的余地。'
    return dict(check=check+'摘录只是核对位置。有冲突才就近修改，无需为了统计差异重写。',**cues)


def requests_examples(text):
    return bool(_TRANSFER.search(text) or transfer.source_focus(text)
                or re.search(r'对比.{1,24}(?:应用到|运用到|迁移到)',text))


def _directions(style,query):
    common='写法以原句为据。借鉴停顿、句尾语气、虚词和语句衔接，不照搬题材、措辞或机械凑比例。'
    if _VERSE.search(query):
        direction=('分清排版行和诗句。以标点、换行和原作逐句核对章法，留意视角、意象的转折与收束。'
                   '同样长的句子未必对仗，字面相似无法确认押韵或平仄。')
        check=('按需要根据 clauseLayout 和原文核对断句、句数与字数。复读转折和句尾，'
               '检查每个意象与新场景的关系，保留含蓄处。')
    elif _STORY.search(query):
        direction=('创作时先在心里分解场景，按人物所知和身份选择不同的发话方式，'
                   '对照相邻上下句如何起承、转折、插入动作、埋伏与回应。按新人物、新事实和时代重写。'
                   '让人物为眼前不同的事情开口，留意物件如何随动作在场景之间转移。'
                   '留意叙述与引语的篇幅和长短句变化。要求留白时不要再用旁白揭示答案。')
        check=('先沿 continuity 和草稿上下文核对人物动作、物件位置的变化，检查数字能否相互印证、'
               '人物何时得知消息以及铺垫如何收回。前后相同的词不一定指同一件事。只修补确实缺失的过渡。')
    else:
        direction=('先辨明体裁和读者，比较开篇、段落推进与收束，区分常用表达和题材词。'
                   '参考组织方式时保留新题目的事实、适用条件与例外，分清原作者的经历和自己的判断。')
        check='核对前后指代和段落衔接，复查数字、时间、引文和推论适用的条件。'
    note=common+direction+'仅在用户要求时另列写作依据。'
    if (query and _TRANSFER.search(query) and _COMPOSE.search(query)
            and not _SKIP_REVIEW.search(query) and style.get('sampledPassages')
            and not style.get('draftStats')):
        note+=(' 在用户允许本地工具时，先用 knowledge_search 以 mode="style"、draft=本次原创试稿'
               '（完整短篇或一段有代表性的正文，不附问题、资料或引文）在当前范围对照一次。'+check+
               '再依据 guidance 取舍，保持用户指定的用字、视角、内容与留白。'
               '不要联网传送草稿，也不展示内部检查过程。')
    return note


def context(result,budget,*,references=None,query=''):
    """A bounded reading brief. Keep examples attached to their own citations."""
    records=[]
    total=0
    def emit(row):
        nonlocal total
        text=json.dumps(row,ensure_ascii=False,separators=(',',':'))
        if total+len(text)+1>budget:return False
        total+=len(text)+1
        records.append(text)
        if references is not None and row.get('ref'):references.add(row['ref'])
        return True
    direction=''
    if style:=result.get('craft'):
        direction=_directions(style,query)
        if style.get('clauseLayout'):emit({'clauseLayout':style['clauseLayout']})
        sequences=style.get('sequences',{})
        if sequences.get('observations'):emit({'sequence':sequences['observations']})
        # Preserve full local sequences even in small contexts. These contain
        # transitions that a 76-character example may cut in half.
        for example in sequences.get('examples',()):
            emit({k:example[k] for k in ('ref','location','feature','excerpt')})
        groups=style['dimensions']
        for group in groups:
            emit({'aspect':group['label'],'observations':group['observations']})
        if style.get('guidance'):emit({'consider':style['guidance']})
        for group in groups:
            if not group['examples']:continue
            example=group['examples'][0]
            emit(dict(aspect=group['label'],**{k:example[k] for k in ('ref','location','feature','excerpt')}))
    elif review:=result.get('synthesis'):
        direction=('将证据用于新问题时核对原理、前提、适用边界和反例，区分资料所述、迁移推断与待验假设，给出可复核的下一步。'
                   '共现不是因果，抽样空白不表示全库不存在。补查要用 knowledge_search，不得把私有材料当作联网检索词。')
        roles={}
        if plan:=review.get('transfer'):
            direction+=(' 先找出源情境的条件、行动、结果和反例，再核对新情境变了什么。'
                        'cue 仅为查阅提示，不代表原文已证实。指出不可照搬的环节，并给出可否证的对照办法。')
            for cue in plan['cues']:
                roles.setdefault(cue['cid'],[]).append(transfer.LABELS[cue['role']])
            if plan['unseen']:emit({'未在样本识别的线索':[transfer.LABELS[r] for r in plan['unseen']]})
        order=sorted(review['evidence'],key=lambda row:row['cid'] not in roles)
        visible=set()
        for row in order:
            part={k:row[k] for k in ('cid','ref','title','location','body')}
            if row.get('related'):part['related']=True
            if row.get('contextHint'):part['contextHint']=row['contextHint']
            if row['cid'] in roles:part['cue']=roles[row['cid']]
            if emit(part):visible.add(row['cid'])
        # Do not let long user questions or generated lookup terms crowd out
        # the attributed passages that justify them.
        for key in ('relations','gaps','followUps'):
            group=[e for e in review[key] if set(e['cids'])<=visible]
            if group:emit({key:group[:3]})
    return direction,records


def _separate_mentions(text,items):
    """Return a concrete pair found only in distinct sources or chapters.

    This is about the passages we returned, never a judgement about the
    premise. Keep paraphrases and negations for the reader to resolve.
    """
    if len(items)<2 or not 6<=len(text)<=112:return []
    groups={(r['source'],r.get('chapter') or 0) for r in items}
    if len(groups)<2:return []
    # Use whole explicit phrases. Do not invent missing names from single
    # characters, turn a missing query n-gram into a warning or include titles.
    candidates={}
    units=retrieval.QUESTION.sub(' ',text)
    for phrase in re.split(r'[\s、，,。.!?？：:与和跟或将把给由被在于的是了用让从向到先后再]',units):
        for word in retrieval.WORDS.findall(phrase):
            han=bool(retrieval.CJK.match(word))
            if not (3 if han else 5)<=len(word)<=16 or word in retrieval.STOP:continue
            if not han and not (word.isalnum() and any(c.isdigit() for c in word)):continue
            candidates.setdefault(word,set())
    if len(candidates)<2:return []
    for r in items:
        body=retrieval.normal(r['body']).translate(retrieval.HAN_FOLD)
        tokens=set(retrieval.WORDS.findall(body))
        for key in candidates:
            if key in tokens or retrieval.CJK.match(key) and key in body:
                candidates[key].add((r['source'],r.get('chapter') or 0))
    found=sorted((k for k,v in candidates.items() if v),key=len,reverse=True)
    for i,left in enumerate(found):
        for right in found[i+1:]:
            if candidates[left].isdisjoint(candidates[right]):
                return [left,right]
    return []


def search(store,book,query,**options):
    """Share a single scope across every pass, UI and all native kernels."""
    if not isinstance(query,str) or len(query)>4096:raise ValueError('检索问题过长')
    mode=options.get('mode','auto')
    draft=options.pop('draft','')
    if not isinstance(draft,str) or len(draft)>MAX_DRAFT:raise ValueError('草稿不得超过 16384 字符')
    if draft and mode not in ('style','auto'):raise ValueError('请用文风模式对照草稿')
    text=retrieval.normal(query).translate(retrieval.HAN_FOLD)
    auto=mode=='auto'
    style=mode=='style' or bool(auto and (draft or _TRANSFER.search(text)))
    expand=mode==EXPLORE or bool(auto and not style and (_EXPAND.search(text) or transfer.enabled(text) and transfer.source_focus(text)))
    if expand:
        options['mode']='connections' if query.strip() else 'overview'
        # The proposed setting is often much more detailed than the source
        # principle. Keep the full user query and every explicit subquestion.
        focus=transfer.source_focus(query)
        if focus and not options.get('questions'):options['questions']=[focus]
    elif mode=='style' or draft or style and retrieval._writing_focus(query) is None:options['mode']='style'
    scope={k:v for k,v in options.items() if k in ('sources','start','end','section_start','section_end','cancel')}
    # A narrow answer can otherwise lose the paragraph that defines a
    # nickname used in a leading hit. Reuse the same local shortlist.
    limit=options.get('limit',8)
    lookup=bool(query.strip() and not (style or draft or options.get('questions')) and
                options.get('mode','auto') in ('answer','auto','connections'))
    widen=lookup and type(limit)==int and 3<=limit<=8 and len(query)<=220 and (
        not auto or retrieval.mode_for(query) in ('answer','connections') and retrieval._writing_focus(query) is None)
    result=store.search(book,query,**({**options,'limit':12} if widen else options))
    style=style or result['mode']=='style'
    reserve=result['items']
    if widen:result['items']=reserve[:limit]
    if lookup and result['mode'] in ('answer','connections'):
        terminology.extend(store,book,query,scope,result,limit)
        if limit>=3 and 'terminology' not in result['methods'] and len(query)<=220:
            from . import reading_links
            nearby=reserve[:8]
            if terminology.prefer_context(query,nearby):
                result['items']=(nearby+reserve[8:])[:limit]
                result['methods'].append('terminology')
            elif reading_links.prefer_links(query,reserve):
                result['items']=reserve[:limit]
                result['methods'].append('reading_links')
        # A keyword present only in a dropped candidate does not support
        # the visible answer. Preserve prior verification requirements.
        if (widen and result['mode']=='answer' and not result.get('verification')
                and not retrieval.QUOTED.search(query)
                and (absent:=retrieval._missing_concept(query,result['items']))):
            result['unmatchedTerms']=absent
            result['verification']='返回段落只覆盖部分检索词。复核原文或换措辞再查，不能仅凭同名确认事实。'
    if not (expand or style):
        if (result['mode'] in ('answer','connections') and not options.get('questions') and
                not result.get('verification') and (pair:=_separate_mentions(text,result['items']))):
            result['splitMentions']=pair
            result['verification']='这两处表述仅在所列不同章或不同来源中命中。请查看上下文，核实是否同一事件。'
        return result
    # Preserve usable passages if one optional sample or neighbouring
    # shard is unavailable. Direct reads and cancellation still fail fast.
    status={}
    sample=store.sample(book,limit=160 if style else 96,status=status,**scope)
    if style:
        from . import craft
        checks,coverage=_checks(store,book,draft,scope,sample,status) if draft.strip() else ([],None)
        details=craft.analyze(sample,draft=draft,checks=checks,cancel=scope.get('cancel'))
        details['sampledSections']=len({(r['source'],r['section']) for r in sample})
        if coverage and 'overlap' in details:details['overlap']['scope']=coverage
        result['craft']=details
        if sample:result['style']=retrieval.style_profile(sample)
        result['methods'].append('craft')
    if expand:
        result['mode']=EXPLORE
        result['synthesis']=_refine(store,book,query,options,result['items'],sample,status)
        result['methods'].append('synthesis')
    failures={key:True for key in ('busy','missing') if status.pop(key,False)}
    if failures:
        status.update(partial=True,degraded=True)
        result.setdefault('corpus',{}).update(failures)
    if status.get('partial') and 'corpus' in result:result['corpus']['truncated']=True
    result.update(status)
    return result
