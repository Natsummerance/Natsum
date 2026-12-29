"""Return exact passages and candidate draft locations for an attribution check.

This is local alignment. The selected model must still check who did what,
the order and conditions, and whether the draft merely cites a detail.
"""
from __future__ import annotations

from collections import Counter
import math
import re

from . import retrieval, study

MAX_REFS=6
_CREDIT=re.compile(r'真实细节|事实依据|原文引用|引[证用]|[附给列].{0,12}(?:来源|出处|原文)|'
                   r'\b(?:cite|citations?|references?|sourced details|real details)\b',re.I)
_NO_CREDIT=re.compile(r'(?:不[必用要需]?|无需|避免|勿|别|省略|不用附)[^。！？\n，,]{0,10}(?:引[用证文]|出处|来源|参考|标注|附注)|'
                      r"\b(?:no|avoid|without|skip|do not|don['’]t)\b[^.?!,\n]{0,28}\b(?:cite|citations?|sources?|references?)\b",re.I)
_CLAUSE=re.compile(r'[。！？?!\n]+|[.](?=\s|$)')
_NUMBERS=re.compile(r'\d{1,8}(?:[.:：]\d{1,4})?(?:[%％°℃]|小时|分钟|厘米|毫米|秒|天|年|月|日|时|分|点|米|个|人|号|次|轮|件|层|张)?')
_LIMITS=re.compile(r'不得|不宜|仅限|才能|只在|只有|除非|禁止|例如|其中一|这次|此次|本次|当时|至少|建议|通常|可能|'
                   r'\b(?:only|unless|must|never|not|during|example|minimum|typically|usually|should|may)\b',re.I)


def direction(query,result):
    if result.get('synthesis'):
        if result['synthesis'].get('transfer'):
            return ('设计对照时，明确改变的因素和固定条件，所比较的量要同单位、同观察时点。'
                    '新拟的试验水平须标明为提议，不得写成已有数据。')
        return ''
    if result.get('craft') or result.get('style'):return ''
    text=retrieval.normal(retrieval.QUOTED.sub(' ',query)).translate(retrieval.HAN_FOLD)
    if (not _CREDIT.search(text) or _NO_CREDIT.search(text) or not study._STORY.search(text)
            or not study._COMPOSE.search(text) or study._SKIP_REVIEW.search(text)):return ''
    return ('先选原文能直接支持的独立细节，逐一写进情节。核对人物、动作、次序和条件。'
            '不能把个案概括成通则，反向改写须区分原文和虚构。'
            '交稿前可用一次 knowledge_search，传 draft=正文（不含注释）、verifyRefs=准备引用的 ref 数组，'
            '逐条检查正文里是否真的写到，修正后再按用户要求标注。不得外传草稿。')


def _passages(draft):
    start=0
    for end in [*(m.end() for m in _CLAUSE.finditer(draft)),len(draft)]:
        for i in range(start,end,240):
            segment=draft[i:min(i+240,end)]
            text=segment.strip()
            if not text:continue
            a=i+len(segment)-len(segment.lstrip())
            words=_words(text)
            if words:yield a,text,words
        start=end


def _words(text):
    return {x for x in retrieval.terms(text) if len(x)>1}|set(_NUMBERS.findall(text))


def _unique(pattern,text):
    return list(dict.fromkeys(m[0] for m in pattern.finditer(text)))[:12]


def align(draft,items):
    """Rare shared words find review locations, never entailment scores."""
    segments=list(_passages(draft))
    source=[_words(row['body']) for row in items]
    df=Counter(word for words in source for word in words)
    weights={word:1+math.log((len(items)+1)/(n+1)) for word,n in df.items()}
    seen={}
    for row,terms in zip(items,source):
        row['sourceFigures']=_unique(_NUMBERS,row['body'])
        row['qualifiers']=_unique(_LIMITS,row['body'])
        best=0
        for start,text,words in segments:
            shared=terms & words
            if not shared:continue
            score=math.fsum(weights[w] for w in shared)/math.sqrt(len(words)+3)
            if score>best:
                best=score
                row['draftMatch']=dict(start=start,end=start+len(text),text=text,
                                       shared=sorted(shared,key=lambda w:(-weights[w],w))[:8],
                                       figures=_unique(_NUMBERS,text))
        if best:
            hit=row['draftMatch']
            prev=seen.setdefault(hit['start'],hit)
            if prev is not hit:prev['sameSentence']=hit['sameSentence']=True


def check(store,active,book,sources,limits,args):
    refs=args['verifyRefs']
    draft=args.get('draft','')
    if (not 1<=len(refs)<=MAX_REFS or not draft.strip() or len(draft)>study.MAX_DRAFT
            or any(k in args for k in ('job','offset','questions')) or args.get('mode','auto') not in ('auto','style')):
        raise ValueError('请单独传入正文 draft 与 1–6 个本轮已读的段落 verifyRefs')
    if '#natsum-source-' in draft:raise ValueError('draft 仅填创作正文，出处链接另放在 verifyRefs')
    bounds=(limits.get('start',0),limits.get('end',2**31-1)) if limits else None
    if bounds and (not all(type(x)==int for x in bounds) or not 0<=bounds[0]<=bounds[1]<2**63):
        raise ValueError('章节序号无效')
    ids=list(dict.fromkeys(active.knowledge_citations.seen(ref.strip()) for ref in refs))
    rows=[]
    for cid in ids:
        if active.cancelled.is_set():raise InterruptedError('已取消')
        data=store.read(book=book,sources=sources,cid=cid,before=0,after=0)
        row=study.contiguous(data,bounds)['items'][0]
        rows.append({k:row[k] for k in ('ref','cid','title','location','source','body')})
    align(draft,rows)
    return dict(mode='draft_review',next=(
        '逐条比对正文和原段。draftMatch 仅按词面定位，可能误配或漏掉意译。'
        '同句可含不同细节，核对数字、条件、人物、动作和先后，区分个案和普遍做法。'
        '若注释才出现某个事实，补入情节或另选依据。勿照搬原句。'),items=rows)
