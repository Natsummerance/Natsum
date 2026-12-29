"""Local form exemplars for generation. Preserve order, boundaries and provenance.

A book may mix dialogue, continuous narration and verse. The mean of all
three is a poor example of any one of them. Select representatives inside
each form without using people, places, keywords or the user's draft.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from statistics import median
import re

from .retrieval import CJK, WORDS

# Use a closed vocabulary for construction labels. Don't confuse an entity
# repeated near an opening quotation with a reusable turn of phrase.
_LEAD=re.compile(
    r'(?:[忙笑又便只因却卻连連遂忽低轻輕叹嘆]|回头|回頭|低声|低聲|冷笑|摇头|搖頭|急忙|连忙|連忙|一面)?'
    r'(?:答道|問道|问道|說道|说道|說|说|道|問|问|答|叫|喊|曰|回道|叫道|回說|回说|接道)'
    r'(?=[ \t]*[:：,，]?[ \t]*$)|\b(?:said|asked|replied|answered|whispered|cried|dit|répondit|dijo|sagte)'
    r'(?=[ \t]*[:,]?[ \t]*$)',re.I)
_CONNECT=re.compile(
    r'便|又|遂|卻|却|只见|只見|原来|原來|正在|忽然|只得|不觉|不覺|仍旧|仍舊|不料|谁知|誰知|'
    r'此时|此時|如今|随后|隨後|既然|于是|於是|因而|然后|然後|可是|然而|直到|倒是|竟然|不过|不過|岂知|豈知|'
    r'\b(?:when|then|now|meanwhile|but|instead|until|yet|however|though|suddenly|puis|mais|alors|pero|luego|dann|doch)\b',re.I)
_STOP=re.compile(r'[。．！？!?…؟।\r\n]|\.(?!\d)(?=\s|[”’」』"»]|$)')
_ASK=re.compile('[?？؟]')
_FORMS={'turns':'连续引语','flow':'连续叙述','lines':'分行与停顿'}


@dataclass(frozen=True)
class _Candidate:
    part: object
    start: int
    end: int
    lengths: tuple
    question: bool=False

    def area(self):
        row=self.part.row
        return (self.part.source(),row.get('section',row.get('chapter',row.get('seq'))))

    def text(self):
        return self.part.body[self.start:self.end]


def _lanes(part,framing,links):
    text=part.body
    last=0
    segments=[]
    # Nearby quotations are one candidate only if both are complete.
    # No invented speaker attribution, no excerpts spanning paragraphs.
    for i,(a,b) in enumerate(part.quotes):
        if found:=_LEAD.search(text,max(last,a-17),a):
            framing[found[0].lower()].add(part)
        segments.append((last,a))
        if i:
            start=part.quotes[i-1][0]
            between=text[last:a]
            if b-start<=256 and len(between)<=90 and not re.search(r'\n\s*\n',between):
                left=max(part.quotes[i-2][1] if i>=2 else 0,start-34)
                for m in _STOP.finditer(text,left,start):
                    left=m.end()
                if not left or left>start-34:start=left
                bridge=sum(len(t) if CJK.match(t) else 1 for t in WORDS.findall(between))
                widths=(part.quote_sizes[i-1],bridge,part.quote_sizes[i])
                yield 'turns',_Candidate(part,start,b,widths,bool(_ASK.search(text,start,last)))
        last=b
    segments.append((last,len(text)))
    for left,right in segments:
        for match in _CONNECT.finditer(text,left,right):
            links[match[0].lower()].add(part)
    spans=part.clauses if part.regular else part.sentences
    qi=0
    run=[]
    for a,b in spans:
        start=part.tokens[a].start
        end=part.tokens[b-1].end
        while qi<len(part.quotes) and part.quotes[qi][1]<=start:qi+=1
        if qi<len(part.quotes) and part.quotes[qi][0]<end:
            run=[]
            continue
        gap=text[run[-1][1]:start] if run else ''
        if re.search(r'\n\s*\n',gap) or (gap and not part.regular and '\n' in gap):
            run=[]
        run.append((start,end,b-a))
        del run[:-3]
        if len(run)!=3 or end-run[0][0]>256:continue
        upper=part.tokens[b].start if b<len(part.tokens) else len(text)
        if qi<len(part.quotes):upper=min(upper,part.quotes[qi][0])
        if stop:=_STOP.search(text,end,min(end+5,upper)):upper=stop.end()
        end=min(end+4,upper)
        lengths=tuple(size for _,_,size in run)
        if sum(lengths)<9:continue
        kind='lines' if part.regular else 'flow'
        yield kind,_Candidate(part,run[0][0],end,lengths)


def _rank(pool):
    # A medoid around coordinate medians, with robust scales. All lengths
    # describe the same form. One long speech cannot set the target.
    columns=list(zip(*(c.lengths for c in pool)))
    centers=[median(col) for col in columns]
    scales=[max(1,median(abs(n-mid) for n in col)) for col,mid in zip(columns,centers)]
    def distance(c):
        return sum(abs(n-mid)/scale for n,mid,scale in zip(c.lengths,centers,scales))
    return sorted(pool,key=distance)


def _recurring(label,seen):
    counts=Counter({k:len(v) for k,v in seen.items() if len(v)>=3})
    if counts:
        return label+'（按不同样本段计）'+'、'.join(f'{key} {n}' for key,n in counts.most_common(5))


def profile(parts,cancel):
    """Return compact model-side notes and exact references into the same sample."""
    framing,links=defaultdict(set),defaultdict(set)
    pools=defaultdict(list)
    for part in parts:
        if cancel and cancel():raise InterruptedError()
        for kind,c in _lanes(part,framing,links):
            if not re.search(r'[\ufffd□]',c.text()):pools[kind].append(c)
    observations=[v for v in (_recurring('引语前用法',framing),_recurring('引语外衔接',links)) if v]
    examples=[]
    if not pools:return dict(observations=observations,examples=[])
    forms=sorted(pools,key=lambda k:len({c.part for c in pools[k]}),reverse=True)
    used=set()
    seen=set()
    def choose(kind,pool):
        eligible=[c for c in pool if c.part not in seen]
        if not eligible:return
        ordered=_rank(eligible)
        pick=next((c for c in ordered if c.area() not in used),ordered[0])
        used.add(pick.area())
        seen.add(pick.part)
        row=pick.part.row
        examples.append(dict(feature=_FORMS[kind],ref=row.get('ref',''),location=row.get('location','')[:90],
                             title=row.get('title','')[:90],start=pick.start,end=pick.end,excerpt=pick.text()))
    for kind in forms:
        choices=pools[kind]
        # Do not let one stray quotation or one insert dictate a book's voice.
        if len({c.part for c in choices})<min(2,len(parts)):continue
        if kind=='turns':
            asking=[c for c in choices if c.question]
            if asking:observations.append(f'相邻引语中前一处含问号 {len(asking)}/{len(choices)}')
        choose(kind,choices)
    if examples and len(examples)<3:
        key=forms[0]
        possible=pools[key]
        if key=='turns':
            questions=[c for c in possible if c.question and c.part not in seen]
            if len(questions)>=3:possible=questions
        choose(key,possible)
    return dict(observations=observations,examples=examples)
