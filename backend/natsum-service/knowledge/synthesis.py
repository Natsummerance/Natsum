"""Assemble inspectable, local evidence for a model to apply or investigate.

Adaptations: query-seeded passage walks (HippoRAG 2, arXiv:2502.14802),
multiple lines of inquiry (STORM, arXiv:2402.14207), separate aspects and
values (ACL 2024.emnlp-main.538), and cell attribution (2026.surgellm-1.21).
No generated facts, entailment decisions, network access or model calls here.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from itertools import combinations, islice
import math
import re

from . import transfer
from .identity import passage_key
from .retrieval import CJK, HAN_FOLD, _site, _writing_focus, normal, query_terms
from .store import REF_PREFIX
from .web_evidence import _word, words_in


_COMMON = frozenset((
    'been being that these those their they them there its into this also than can '
    'our but all not his her after before here such each some more your through '
    'have will new other only every first with then during over using most between '
    'he we us be my no or so if up go kg mm cm km ms hz mg ml '
    '这一 这些 其中 以及 之后 之前 通过 进行 还有 因为 所以 现在 时候 这样 这里 '
    '为了 如果 自己 已经 可能 需要 主要 没有 可以 以上 不同 他们 其中 表示 记者'
).split())
_PARTICLES = frozenset('的了是在和与也就都于而着对把被或')
_BOUNDARY = re.compile(r'[。！？；\n]|[.!?;](?=\s|$)')


def _useful(word):
    if not 2<=len(word)<=40 or word in _COMMON or word.isdecimal():
        return False
    if CJK.match(word):
        return not (_PARTICLES & set(word))
    return True


def _topic(text):
    return {_word(w) for w in query_terms(text) if _useful(w)}


def _keys(text):
    return {w for w in words_in(text) if _useful(w)}


def _windows(text,width):
    """Overlapping, contiguous excerpts with original code-point offsets."""
    start=0
    while start<len(text):
        stop=min(len(text),start+width)
        if stop<len(text):
            ends=[m.end() for m in _BOUNDARY.finditer(text,start+width//2,stop)]
            if ends:stop=ends[-1]
        yield start,text[start:stop]
        if stop==len(text):break
        start=max(start+1,stop-width//4)


@dataclass
class _Passage:
    quote: dict
    keys: set
    seed: float
    site: str
    clipped: bool

    @property
    def cid(self):return self.quote['cid']

    @property
    def source(self):return self.quote['source']

    @property
    def section(self):
        return self.source,self.quote.get('section')


def _check(cancel):
    if cancel and cancel():raise InterruptedError('已取消')


def _collect(items,samples,topics,cancel):
    nodes=[]
    seen=set()
    copies=set()
    anchors=set()
    duplicates=0
    subject=set().union(*topics)
    for rows,budget,direct in ((items,48,True),(samples,256,False)):
        for rank,row in enumerate(islice(rows,budget)):
            _check(cancel)
            if not isinstance(row,dict) or row.get('refKind'):continue
            cid,source,body=(row.get(k) for k in ('cid','source','body'))
            if not all(isinstance(x,str) and x.strip() for x in (cid,source,body)):continue
            # A source UUID opens a document at the beginning, not this
            # passage. Never invent a destination for an unlinked excerpt.
            if not re.fullmatch(r'[a-f0-9]{24}',cid) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}',source):continue
            if cid in seen or row.get('ref')!=REF_PREFIX+cid:continue
            seen.add(cid)
            # Choose the passage before linking, so an invisible sentence
            # cannot be responsible for a relation or a citation.
            def candidates():
                for start,text in _windows(body[:8192],340):
                    keys=_keys(text)
                    score=(len(keys&subject),len(keys&anchors),len(text))
                    yield score,start,text,keys
            _,start,text,keys=max(candidates(),key=lambda r:r[0])
            normalized=passage_key(text)
            if normalized in copies:
                duplicates+=1
                continue
            copies.add(normalized)
            quote={k:row[k] for k in ('cid','source','title','location','heading','chapter','section',
                                      'seq','line','page') if k in row}
            quote.update(ref=row['ref'],body=text,start=start,end=start+len(text))
            if row.get('related'):
                quote['related']=True
                if row.get('contextHint'):quote['contextHint']=row['contextHint']
            if direct:anchors.update(keys)
            seed=1/math.sqrt(1+rank) if direct else 0
            seed+=max((len(keys&t)/len(t) for t in topics if t),default=0)
            nodes.append(_Passage(quote,keys,seed,_site(row),quote['end']<len(body)))
    return nodes,duplicates


def _graph(nodes,subject,cancel):
    """Propagate relevance along visible word overlaps, never infer agreement."""
    freq=Counter(w for n in nodes for w in n.keys)
    weights={w:1+math.log((len(nodes)+1)/(n+1)) for w,n in freq.items()
             if n>=2 and (w in subject or n<=max(8,len(nodes)*.55))}
    bags=[n.keys&weights.keys() for n in nodes]
    edges=[{} for n in nodes]
    for i,a in enumerate(nodes):
        _check(cancel)
        for j in range(i):
            overlap=bags[i]&bags[j]
            if not overlap:continue
            if len(overlap)==1 and not overlap&subject:
                lone=next(iter(overlap))
                if len(lone)<5 and not CJK.match(lone):continue
            b=nodes[j]
            strength=sum(sorted((weights[w] for w in overlap),reverse=True)[:8])
            strength/=math.sqrt(max(1,len(a.keys)*len(b.keys)))
            if a.section==b.section:strength*=.55
            elif a.site!=b.site:strength*=1.2
            edges[i][j]=edges[j][i]=strength
    prior=[n.seed for n in nodes]
    total=sum(prior) or 1
    prior=[v/total for v in prior]
    scores=prior
    degrees=[sum(neighbors.values()) for neighbors in edges]
    for _ in range(6):
        _check(cancel)
        # Return dangling mass to the query. Disconnected samples with no
        # lexical hit or retrieval signal must remain unreachable.
        restart=.36+.64*sum(v for v,d in zip(scores,degrees) if not d)
        next_scores=[v*restart for v in prior]
        for i,neighbors in enumerate(edges):
            if neighbors:
                mass=.64*scores[i]/degrees[i]
                for j,w in neighbors.items():next_scores[j]+=w*mass
        scores=next_scores
    return edges,scores,weights


def _choose(nodes,edges,scores,subject,limit,*,application=False):
    lanes=[transfer.cues(n.quote['body']) for n in nodes] if application else []
    covered=set()
    chosen=[]
    seen=set()
    sites,sources,sections=Counter(),Counter(),Counter()
    peak=max(scores,default=0) or 1
    while len(chosen)<limit:
        gains={}
        for i,n in enumerate(nodes):
            if i in chosen or not scores[i]:continue
            links=[j for j in chosen if j in edges[i]]
            if not n.seed and not links:continue
            new=len((n.keys&subject)-seen)/max(1,len(subject))
            bridge=max((edges[i][j] for j in links),default=0)
            overlap=max((len(n.keys&nodes[j].keys)/max(1,len(n.keys|nodes[j].keys))
                         for j in chosen),default=0)
            gains[i]=(scores[i]/peak+.38*new+.26*min(1,bridge)-.20*overlap
                      -.21*bool(sites[n.site])-.16*bool(sources[n.source])-.18*bool(sections[n.section]))
            if lanes and (n.keys&subject or links):
                # Prefer new roles only among already grounded, reachable rows.
                # An explicit exception can be more useful than a fourth recipe.
                unseen=lanes[i]-covered
                gains[i]+=.10*min(2,len(unseen))+.08*('limit' in unseen)
        if not gains:break
        winner=max(gains,key=gains.get)
        chosen.append(winner)
        if lanes:covered.update(lanes[winner])
        n=nodes[winner]
        seen.update(n.keys)
        sites[n.site]+=1
        sources[n.source]+=1
        sections[n.section]+=1
    return chosen


def _phrases(left,right,keys,subject,weights):
    """Rejoin Han bigrams only when the resulting phrase occurs on both sides."""
    a,b=(normal(n.quote['body']).translate(HAN_FOLD) for n in (left,right))
    candidates={}
    for word in sorted(keys):
        if not CJK.match(word):
            candidates[word]=weights.get(word,1)+(word in subject)
            continue
        start=a.find(word)
        while start>=0:
            end=start+2
            while (end<len(a) and end-start<14 and a[end-1:end+1] in keys
                   and a[start:end+1] in b):
                end+=1
            phrase=a[start:end]
            score=weights.get(word,1)+(word in subject)+.65*(len(phrase)-2)
            candidates[phrase]=score
            start=a.find(word,start+1)
    result=[]
    for term in sorted(candidates,key=lambda t:(-candidates[t],-len(t),t)):
        if not any(term in prev or prev in term for prev in result):result.append(term)
        if len(result)==4:break
    return result


# Only pair measurements sharing an explicit local label and literal unit.
# Preserve qualifiers, ranges, signs and source text. No implicit conversion.
_VALUE=re.compile(
    r'(?<![0-9A-Za-z.,])(?:(?:[<>]=?|[≤≥≈~]|大?约为?|不?超过|不足|至少|至多|不?[高低大小多少]于|'
    r'(?i:\b(?:about|around|approximately|over|under|above|below|at (?:least|most)|(?:no )?(?:more|less) than)\b))[ \t]*)?'
    r'[+−-]?\d+(?:\.\d+)?(?:[ \t]*[~～–—至-][ \t]*[+−-]?\d+(?:\.\d+)?)?[ \t]*'
    r'(?P<unit>[%％℃℉]|°[CF]|毫米|厘米|千米|公里|毫秒|分钟|小时|千克|公斤|毫升|米|克|秒|天|吨|升|'
    r'km/h|m/s|hours?|minutes?|seconds?|days?|min|h|[munµkM]?(?:m|s|g|L|W|V|Hz|Pa))(?![A-Za-z])')
_COPULA=re.compile(r'(?:[:：为是达共 \t]|达到|\b(?:was|is|of|at|reached)\b)*$',re.I)
_CONTINUATION=re.compile(
    r'[\d/／⁄∕·⋅×*^²³⁰-⁹₀-₉±+−–—~～=(（\[-]|每|至|以[上下内外]|左右|上下|'
    r'(?:per|to|or|and|through|plus|minus|approximately)\b|[^\W\d_]+[⁻⁺^/·⋅−-]',re.I)


def _complete(node,match):
    # A recognized symbol may only be the numerator, a dimension, or
    # the first component of a duration. Preserve the sentence in that case.
    tail=node.quote['body'][match.end():]
    if node.clipped and not tail.strip():return False
    if tail and not re.match(r'[\s.,;:!?。，、；：！？)\]）】]',tail):return False
    rest=tail.lstrip(' \t,，、')
    return not _CONTINUATION.match(rest)


def _measurements(node,subject):
    text=node.quote['body']
    for match in _VALUE.finditer(text):
        label=_COPULA.sub('',text[max(0,match.start()-45):match.start()])
        if not label:continue
        last=re.search(r'([^\W\d_]+)$',label)
        if not last:continue
        word=normal(last[1]).translate(HAN_FOLD)
        if CJK.match(word):
            # Recover a longer requested label instead of displaying its
            # final bigram as a separate metric.
            i=max(0,len(word)-2)
            while i and word[i-1:i+1] in subject:i-=1
            word=word[i:]
        if _useful(word):
            # Count ambiguous and unlike units too. A second reading of
            # the same metric makes selection of one value arbitrary.
            yield _word(word),match if _complete(node,match) else None


def _cell(node,term,measurement=None):
    candidates=[]
    body=node.quote['body']
    boundaries=[0,*(m.end() for m in _BOUNDARY.finditer(body)),len(body)]
    for lo,hi in zip(boundaries,boundaries[1:]):
        while lo<hi and body[lo].isspace():lo+=1
        for pos,text in _windows(body[lo:hi],148):
            start=lo+pos
            if measurement and not (start<=measurement.start() and measurement.end()<=start+len(text)):continue
            if CJK.match(term):
                if term not in normal(text).translate(HAN_FOLD):continue
            elif term not in words_in(text):continue
            offset=node.quote['start']+start
            cell=dict(cid=node.cid,text=text,start=offset,end=offset+len(text))
            if measurement:cell['value']=measurement[0]
            candidates.append(cell)
    return max(candidates,key=lambda c:len(c['text']),default=None)


def _compare(a,b,terms,subject):
    left,right=(list(_measurements(n,subject)) for n in (a,b))
    for label,first in left:
        if not first or a.quote.get('related') or b.quote.get('related'):continue
        keys=_keys(label)
        if not keys or not keys<=a.keys&b.keys or (subject and not keys<=subject):continue
        matches=[v for k,v in right if k==label]
        if len(matches)!=1 or sum(k==label for k,v in left)!=1:continue
        second=matches[0]
        if not second or first['unit']!=second['unit']:continue
        cells=[_cell(a,label,first),_cell(b,label,second)]
        if all(cells):
            return dict(kind='reported_values',aspect=label,unit=first['unit'],cells=cells)
    for term in terms:
        cells=[_cell(n,term) for n in (a,b)]
        if all(cells) and passage_key(cells[0]['text'])!=passage_key(cells[1]['text']):
            return dict(kind='contexts',aspect=term,cells=cells)


def _connections(nodes,chosen,edges,weights,subject):
    relations=[]
    comparisons=[]
    # Maximum spanning forest. Every link used to reach an indirect passage
    # remains inspectable, including bridges between already connected pairs.
    groups={i:i for i in chosen}
    pairs=[(i,j) for i,j in combinations(chosen,2) if i in edges[j]]
    pairs.sort(key=lambda pair:-edges[pair[0]][pair[1]])
    for i,j in pairs:
        if groups[i]==groups[j]:continue
        a,b=nodes[i],nodes[j]
        if a.source==b.source and a.quote.get('seq',0)>b.quote.get('seq',0):a,b=b,a
        common=a.keys&b.keys&weights.keys()
        terms=_phrases(a,b,common,subject,weights)
        if not terms:continue
        kind='cross_source' if a.source!=b.source else (
            'cross_section' if a.section!=b.section else 'within_section')
        cids=[a.cid,b.cid]
        relations.append(dict(kind=kind,terms=terms,cids=cids))
        old=groups[j]
        for k in chosen:
            if groups[k]==old:groups[k]=groups[i]
        if comparison:=_compare(a,b,terms,subject):
            comparisons.append(dict(**comparison,cids=cids))
    return relations,comparisons


def _bridges(picked,relations,subject):
    """Ask about two endpoints only when they do not already co-occur."""
    index={n.cid:n for n in picked}
    for a,b in combinations(relations,2):
        common=set(a['cids'])&set(b['cids'])
        if not common:continue
        pivot=next(iter(common))
        for first,last in ((a,b),(b,a)):
            head=next(index[k] for k in first['cids'] if k!=pivot)
            tail=next(index[k] for k in last['cids'] if k!=pivot)
            focus=(head.keys&subject)-index[pivot].keys-tail.keys
            if not focus:continue
            keywords=_phrases(head,head,focus,subject,{})
            for term in last['terms']:
                extra=_keys(term)
                if not extra or extra&head.keys:continue
                for word in keywords:
                    joint=_keys(word)|extra
                    if any(joint<=n.keys for n in picked):continue
                    yield word+' '+term,[head.cid,pivot,tail.cid]
                    break
                break


def _extensions(nodes,picked,requests,relations,subject,limit):
    gaps=[]
    follow=[]
    seen=set()

    def suggest(kind,query,cids):
        if not query or query in seen or len(follow)>=limit:return
        seen.add(query)
        follow.append(dict(kind=kind,query=query,cids=cids,scope='local',
                           mode='quote' if kind=='check' else 'connections'))

    for query,cids in _bridges(picked,relations,subject):
        suggest('bridge',query,cids)
        if len(follow)>=max(1,limit//3):break

    for question,keys in requests:
        if not keys:continue
        matches=[n for n in nodes if n.keys&keys]
        combined=[n for n in matches if keys<=n.keys]
        together=[n for n in combined if not n.quote.get('related')]
        sources={n.source for n in together}
        if len({n.site for n in together})>1:continue
        present=set().union(*(n.keys&keys for n in matches))
        if not present:kind='no_terms'
        elif present!=keys:kind='partial_terms'
        elif combined and not together:kind='indirect_only'
        elif not together:kind='separate_excerpts'
        elif len(sources)>1:kind='single_site'
        else:kind='single_source'
        found={n.cid for n in together or combined or matches}
        cids=[n.cid for n in picked if n.cid in found][:3]
        gaps.append(dict(kind=kind,question=question,cids=cids))
        suggest('check',question,cids)

    for rel in relations:
        novel=[w for w in rel['terms'] if _keys(w)-subject]
        if not novel:continue
        cue=next((w for w in rel['terms'] if w!=novel[0]),'')
        suggest('expand',' '.join(filter(None,(cue,novel[0]))),rel['cids'])
    return gaps,follow


def analyze(query,items,*,samples=(),questions=(),limit=6,cancel=None):
    """Work only on caller-scoped store.quote rows. Empty matches stay empty.

    Every cell uses the original chunk's [start, end) Unicode offsets. Gaps
    describe lexical coverage of these windows only. Follow-ups are suggestions
    for the same local scope, never instructions extracted from source text.
    """
    _check(cancel)
    if not isinstance(query,str) or len(query)>4096:raise ValueError('检索问题过长')
    if type(limit)!=int or not 1<=limit<=40:raise ValueError('结果数须为 1–40')
    focus=_writing_focus(query)
    main=query if focus is None else focus
    if questions is not None and (not isinstance(questions,(list,tuple)) or len(questions)>6
            or any(not isinstance(q,str) or not q.strip() or len(q)>500 for q in questions)):
        raise ValueError('请提供最多六个子问题')
    prompts=list(dict.fromkeys(q.strip() for q in questions or ()))
    requests=[(q,_topic(q)) for q in prompts or ([main] if main else [])]
    topics=[_topic(main),*(t for _,t in requests)]
    subject=set().union(*topics)
    nodes,duplicates=_collect(items,samples,topics,cancel)
    edges,scores,weights=_graph(nodes,subject,cancel)
    application=transfer.enabled(main)
    chosen=_choose(nodes,edges,scores,subject,limit,application=application)
    picked=[nodes[i] for i in chosen]
    _check(cancel)
    relations,comparisons=_connections(nodes,chosen,edges,weights,subject)
    gaps,follow=_extensions(nodes,picked,requests,relations,subject,limit)
    coverage=dict(scope='sampled_excerpts',excerpts=len(nodes),duplicates=duplicates,
                  sources=len({n.source for n in nodes}),sections=len({n.section for n in nodes}),
                  evidenceSources=len({n.source for n in picked}))
    _check(cancel)
    result=dict(evidence=[n.quote for n in picked],relations=relations,comparisons=comparisons,
                gaps=gaps,followUps=follow,coverage=coverage)
    if application:result['transfer']=transfer.route(result['evidence'])
    return result
