"""Local paired writing experiment. No network, model, files or training.

The caller supplies disjoint reference and held-out store.quote rows, and
plain-text drafts for the same assignment. Keep the two drafts interchangeable.
The estimators below describe observable text, not literary merit.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, deque
import math
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'backend/natsum-service'))
from knowledge import craft


# A closed list of grammatical markers, fixed before observing either story.
# Ambiguous single characters are surface observations, not part-of-speech tags.
_FUNCTIONS=frozenset('的地得着了过在从向与于至由以而及和之其为也矣乎焉则乃若将把被或但且虽却既又不未仍已才并都只就还') | frozenset(
    'a an the of from to with for by at on in into if as that but yet nor or and not is was were are '
    'de du des un une la le les pour à en sur par et ou mais ni ne que qui dans '
    'el los las del al por para y o sin con si no pero der die das mit und oder im ein eine zu'.split())
_WINDOW=32
_REFERENCES=(
    ('What represents “style” in authorship attribution?', 'https://aclanthology.org/C18-1238/',
     '分开观察语法标记、节奏和题材词，不做作者归属判断。'),
    ('Cutting the Gordian Knot: The Moving-Average Type–Token Ratio (MATTR)',
     'https://doi.org/10.1080/09296171003643098','固定 32 字词滑窗，按有效窗口数加权。'),
    ('Automatic Quote Attribution in Chinese Literary Works','https://aclanthology.org/2024.sighan-1.1/',
     '分开计量引语与引语外人称。没有做说话人消歧。'),
    ('Vector Poetics: Parallel Couplet Detection in Classical Chinese Poetry',
     'https://aclanthology.org/2024.nlp4dh-1.19/','只测相邻分句的同长现象，不能证明语义对仗。'),
    ('Syntactic clustering of the Web','https://doi.org/10.1016/S0169-7552(97)00031-7',
     '用连续字词片段的集合包含率检查近重复。采用直接计数，没有复现聚类算法。'),
    ('Mind the Style Gap: Meta-Evaluation of Style and Attribute Transfer Metrics',
     'https://aclanthology.org/2025.findings-emnlp.1175/','分别报告文体特征、题材线索、重合和基线，不用综合分代替人工评阅。'),
)
_FEATURES=(
    ('lexicalDiversity','词汇','滑窗不重复比例','比例'),
    ('functionRate','虚词','常见虚词标记','每百字词'),
    ('functionDistance','虚词','虚词分布与参照的 Jensen–Shannon 距离','距离'),
    ('medianSentence','节奏','句长中位数','字词'),
    ('sentenceSpread','节奏','句长四分位距','字词'),
    ('medianClause','节奏','分句长中位数','字词'),
    ('quotedShare','对话','成对引语占比','比例'),
    ('quoteRate','对话','成对引语','每百字词'),
    ('medianQuote','对话','引语长中位数','字词'),
    ('firstPerson','人物','引语外第一人称标记','每百叙述字词'),
    ('secondPerson','人物','引语外第二人称标记','每百叙述字词'),
    ('thirdPerson','人物','引语外第三人称标记','每百叙述字词'),
    ('turns','修辞','转折标记','每百字词'),
    ('similes','修辞','比拟标记','每百字词'),
    ('repetitions','修辞','相邻重复字词','每百字词'),
    ('equalClauses','修辞','相邻分句等长比例','比例'),
    ('questions','语气','问号','每百字词'),
)


def _divide(n,d):
    return n/d if d else None


def _quantile(ordered,q):
    if not ordered:return None
    pos=q*(len(ordered)-1)
    lo=int(pos)
    return ordered[lo]+(ordered[math.ceil(pos)]-ordered[lo])*(pos-lo)


def _summary(values):
    ordered=sorted(value for value in values if value is not None)
    return dict(n=len(ordered),p10=_quantile(ordered,.1),median=_quantile(ordered,.5),p90=_quantile(ordered,.9))


def _distance(a,b):
    """Jensen-Shannon distance in base 2. No estimate for a missing distribution."""
    n,m=sum(a.values()),sum(b.values())
    if not n or not m:return None
    total=0.
    for key in sorted(a.keys() | b.keys()):
        p,q=a[key]/n,b[key]/m
        if p:total+=p*math.log2(2*p/(p+q))
        if q:total+=q*math.log2(2*q/(p+q))
    return math.sqrt(max(0.,total/2))


class _Profile:
    """Accumulate all source units without inventing sentences across sample gaps."""
    def __init__(self):
        self.units=self.characters=self.cjk=self.quoted=self.doubles=self.questions=0
        self.equal=self.pairs=self.windows=self.types=0
        self.functions=Counter()
        self.person=Counter()
        self.cues=Counter()
        self.quotes=[]
        self.sentences=[]
        self.clauses=[]
        self.open_size=None
        self.bridged=0
        self.clipped=False

    def _voices(self,part,spans):
        if spans is None or spans==part.quotes:
            self.person.update(person for person,_ in part.voices)
            self.quoted+=part.quoted
            self.quotes.extend(part.quote_sizes)
            return
        # A print cut can leave a closing mark at the beginning of a row.
        # Intersect the actual quote with this slice without inventing marks.
        starts=[t.start for t in part.tokens]
        end=len(part.body)
        narration=[]
        previous=0
        for a,b in spans:
            left=max(0,a)
            right=min(b,end)
            narration.append(part.body[previous:left])
            previous=right
            count=bisect_left(starts,right)-bisect_left(starts,left)
            self.quoted+=count
            if a>=0:self.open_size=0
            if self.open_size is None:
                # The window starts inside a known quote. Its words are
                # quoted, but there is no complete utterance in the window.
                self.clipped=True
                continue
            self.open_size+=count
            if b<=end:
                self.quotes.append(self.open_size)
                self.bridged+=a<0
                self.open_size=None
        narration.append(part.body[previous:])
        # A local orphan can also falsely pair with the next real opening.
        # Reuse the existing language-aware marker rules on visible prose.
        visible=craft._QUOTATION.sub(' ',' '.join(narration))
        if visible.strip():
            self.person.update(person for person,_ in craft._Passage({'body':visible}).voices)

    def add(self,part,spans=None):
        tokens=part.tokens
        self.units+=len(tokens)
        self.characters+=sum(not ch.isspace() for ch in part.body)
        self.cjk+=sum(bool(craft.CJK.match(t.key)) for t in tokens)
        self.functions.update(t.key for t in tokens if t.key in _FUNCTIONS)
        self._voices(part,spans)
        self.cues.update(label for label,_ in part.cues)
        self.questions+=sum(c in '?？؟' for c in part.body)
        self.sentences.extend(b-a for a,b in part.sentences)
        clauses=[b-a for a,b in part.clauses]
        self.clauses.extend(clauses)
        for a,b in zip(clauses,clauses[1:]):
            if min(a,b)<3:continue
            self.pairs+=1
            self.equal+=a==b
        for x,y in zip(tokens,tokens[1:]):
            if x.key==y.key and x.key.isalpha() and not part.body[x.end:y.start].strip(' \t'):
                self.doubles+=1
        windows=len(tokens)-_WINDOW+1
        if windows>0:
            self.windows+=windows
            self.types+=craft._diversity(tokens,_WINDOW)*windows

    def values(self,ref):
        length=self.units
        outside=length-self.quoted
        sentences=sorted(self.sentences)
        spread=(_quantile(sentences,.75)-_quantile(sentences,.25)) if len(sentences)>1 else None
        return dict(lexicalDiversity=_divide(self.types,self.windows),
                    functionRate=_divide(100*sum(self.functions.values()),length),
                    functionDistance=_distance(self.functions,ref.functions),
                    medianSentence=median(sentences) if sentences else None,sentenceSpread=spread,
                    medianClause=median(self.clauses) if self.clauses else None,
                    quotedShare=_divide(self.quoted,length),quoteRate=_divide(100*len(self.quotes),length),
                    medianQuote=median(self.quotes) if self.quotes else None,
                    firstPerson=_divide(100*self.person['一'],outside),
                    secondPerson=_divide(100*self.person['二'],outside),
                    thirdPerson=_divide(100*self.person['三'],outside),
                    turns=_divide(100*self.cues['转折'],length),similes=_divide(100*self.cues['比拟'],length),
                    repetitions=_divide(100*self.doubles,length),equalClauses=_divide(self.equal,self.pairs),
                    questions=_divide(100*self.questions,length))


def _identity(row):
    if row.get('cid') or row.get('ref'):return row.get('cid') or row['ref'].removeprefix('#natsum-source-')
    if row.get('source') and type(row.get('seq'))==int:return row['source'],row['seq']


def _unique(rows,seen):
    kept=[]
    dropped=0
    for row in rows:
        if not isinstance(row.get('body'),str):raise ValueError('原文段须含正文字符串')
        if not row['body'].strip():continue
        key=_identity(row)
        if key is not None:
            if key in seen:
                dropped+=1
                continue
            seen.add(key)
        kept.append(row)
    kept.sort(key=lambda row:(row.get('source') or '',row['seq'] if type(row.get('seq'))==int else -1))
    return kept,dropped


class _Echo:
    """Exact run locations and candidate-side shingle containment in bounded memory."""
    def __init__(self,part):
        self.tokens=part.tokens
        self.edges,self.links,self.sizes,self.ends=craft._automaton(self.tokens)
        keys=[t.key for t in self.tokens]
        self.missing={k:{tuple(keys[i:i+k]) for i in range(len(keys)-k+1)} for k in (3,8)}
        self.totals={k:len(values) for k,values in self.missing.items()}
        self.longest=0
        self.checked=0
        self.location=None
        self.history=deque(maxlen=len(keys))
        self.tail=[]
        self.state=self.length=0

    def add(self,part,joined):
        self.checked+=len(part.tokens)
        if not joined:
            self.state=self.length=0
            self.history.clear()
            self.tail=[]
        ref=part.row.get('ref') or part.row.get('cid')
        sequence=self.tail+[t.key for t in part.tokens]
        for width,wanted in self.missing.items():
            if not wanted:continue
            for i in range(max(0,len(self.tail)-width+1),len(sequence)-width+1):
                wanted.discard(tuple(sequence[i:i+width]))
        self.tail=sequence[-7:]
        for token in part.tokens:
            self.history.append((ref,token.start))
            while self.state and token.key not in self.edges[self.state]:
                self.state=self.links[self.state]
                self.length=self.sizes[self.state]
            if token.key not in self.edges[self.state]:continue
            self.state=self.edges[self.state][token.key]
            self.length+=1
            if self.length>self.longest:
                self.longest=self.length
                stop=self.ends[self.state]+1
                first,start=self.history[-self.length]
                self.location=dict(draftStart=self.tokens[stop-self.length].start,draftEnd=self.tokens[stop-1].end,
                                   ref=first,sourceStart=start,endRef=ref,sourceEnd=token.end)

    def report(self):
        grams={}
        for k,n in self.totals.items():
            matched=n-len(self.missing[k])
            grams[str(k)]=dict(distinct=n,matched=matched,share=_divide(matched,n) if self.checked else None)
        return dict(checked=bool(self.checked),longestRun=self.longest,location=self.location,shingles=grams)


def _fragments(parts,target,low,high):
    """Non-overlapping, comparable held-out stretches. Use natural cuts when possible."""
    if not parts:return
    full=parts[0] if len(parts)==1 else craft._Passage({'body':' '.join(p.body for p in parts)})
    n=len(full.tokens)
    if low<=n<=high:
        yield full
        return
    if n<low:return
    ends=[b for _,b in full.sentences]
    starts=[t.start for t in full.tokens]
    openings={bisect_left(starts,a):a for a,_ in full.quotes}
    quotes=iter(full.quotes)
    quote=next(quotes,None)
    safe=[]
    for end in ends:
        offset=full.tokens[end].start if end<n else len(full.body)
        while quote and offset>=quote[1]:quote=next(quotes,None)
        if not quote or offset<=quote[0]:safe.append(end)
    start=cursor=0
    while n-start>=low:
        left=n-start
        if left<=high:end=n
        else:
            count=max(2,round(left/target))
            goal=start+round(left/count) if count*low<=left<=count*high else start+target
            upper=min(start+high,n-low) if left>=low*2 else start+high
            available=[i for i in safe if start+low<=i<=upper]
            end=min(available,key=lambda i:abs(i-goal),default=min(upper,max(start+low,goal)))
        # Attach an opening mark to the window that contains its first word.
        stop=openings.get(end,starts[end]) if end<n else len(full.body)
        yield craft._Passage({'body':full.body[cursor:stop]})
        cursor=stop
        start=end


def _runs(rows):
    """Only consecutive store rows from one known section may share a quote."""
    first=0
    for i in range(1,len(rows)):
        a,b=rows[i-1],rows[i]
        if (a.get('source') and a['source']==b.get('source') and type(a.get('seq'))==int
                and type(b.get('seq'))==int and a['seq']+1==b['seq']
                and a.get('section')==b.get('section') and a.get('chapter')==b.get('chapter')):
            continue
        yield first,i
        first=i
    if rows:yield first,len(rows)


class _Quotes:
    """Monotone cursor over real outer pairs. Only one span is retained."""
    def __init__(self,text):
        self.pairs=craft.quoted_spans(text)
        self.current=next(self.pairs,None)

    def at(self,start,end):
        spans=[]
        while self.current and self.current[0]<end:
            a,b=self.current
            if b>start:spans.append((a-start,b-start))
            if b>end:break
            self.current=next(self.pairs,None)
        return spans


def _scan(rows,drafts,bounds=None):
    population=_Profile()
    echoes=[_Echo(draft) for draft in drafts]
    windows=[]
    pending=[]
    def flush(offset):
        for fragment in _fragments(pending,*bounds):
            profile=_Profile()
            end=offset+len(fragment.body)
            profile.add(fragment,held_quotes.at(offset,end))
            windows.append(profile)
            offset=end
        pending.clear()
    for first,last in _runs(rows):
        # Only the plain text of this run is shared. Keep token objects
        # bounded to one row or the current length-matched holdout window.
        text=' '.join(rows[i]['body'] for i in range(first,last))
        quotes=_Quotes(text)
        if bounds:held_quotes=_Quotes(text)
        offset=size=window_start=0
        for i in range(first,last):
            part=craft._Passage(rows[i])
            end=offset+len(part.body)
            population.add(part,quotes.at(offset,end))
            for echo in echoes:echo.add(part,i>first)
            if bounds:
                if not pending:window_start=offset
                pending.append(part)
                size+=len(part.tokens)
                if size>=bounds[1] or i==last-1:
                    flush(window_start)
                    size=0
            offset=end+1
    return population,[echo.report() for echo in echoes],windows


def _groups(constraints):
    """Resolve all alternatives once so both drafts see exactly the same constraints."""
    if constraints is None:constraints=[]
    if isinstance(constraints,str):constraints=[constraints]
    groups=constraints.items() if isinstance(constraints,dict) else enumerate(constraints,1)
    for label,alternatives in groups:
        if isinstance(alternatives,str):alternatives=[alternatives]
        if not hasattr(alternatives,'__iter__'):raise ValueError('题材线索须为候选词组')
        terms=[]
        for term in alternatives:
            if not isinstance(term,str) or not (needle:=craft.keys(term)):raise ValueError('题材线索须包含字词')
            terms.append((term,needle))
        if not terms:raise ValueError('每组题材线索至少需要一个候选词')
        yield str(label),terms


def _facts(draft,groups):
    """A phrase hit is a clue for manual checking, never an entailment judgment."""
    keys=[t.key for t in draft.tokens]
    hits=[]
    missing=[]
    for label,alternatives in groups:
        for term,needle in alternatives:
            index=next((i for a,b in draft.sentences for i in range(a,b-len(needle)+1)
                        if keys[i:i+len(needle)]==needle),None)
            if index is not None:
                hits.append(dict(label=label,term=term,start=draft.tokens[index].start,
                                 end=draft.tokens[index+len(needle)-1].end))
                break
        else:missing.append(label)
    n=len(hits)+len(missing)
    return dict(groups=n,matched=len(hits),share=_divide(len(hits),n),hits=hits,missing=missing)


def _dimension(spec,reference,held,baseline,result,comparable):
    key,group,label,unit=spec
    anchor=reference[key]
    b,r=baseline[key],result[key]
    def gap(value):
        return abs(value-anchor) if value is not None and anchor is not None else None
    first,second=gap(b),gap(r)
    closer=None
    if comparable and first is not None and second is not None:
        closer='tie' if math.isclose(first,second,abs_tol=1e-10) else 'baseline' if first<second else 'result'
    values=[item[key] for item in held]
    return dict(key=key,group=group,label=label,unit=unit,reference=anchor,heldOut=_summary(values),
                heldOutGap=_summary(gap(v) for v in values),baseline=b,result=r,
                baselineGap=first,resultGap=second,closer=closer)


def measure(reference,held_out,baseline,result,*,constraints=None):
    """Compare two complete stories to one reference and the same length-matched holdout.

    constraints accepts a mapping from labels to alternative keywords, or
    a sequence of groups. All groups are checked independently in both drafts.
    Does not store draft text, write a report, or call a model.
    """
    if not all(isinstance(s,str) for s in (baseline,result)):raise ValueError('两篇草稿须为纯文本')
    groups=list(_groups(constraints))
    seen=set()
    reference,repeats=_unique(reference,seen)
    held_out,excluded=_unique(held_out,seen)
    drafts=[craft._Passage(dict(body=text)) for text in (baseline,result)]
    if not all(d.tokens for d in drafts):raise ValueError('两篇草稿均须含正文')
    target=round(sum(len(d.tokens) for d in drafts)/2)
    low=max(1,math.ceil(.65*target))
    high=max(low,math.floor(1.35*target))
    ref,ref_echo,_=_scan(reference,drafts)
    held,held_echo,windows=_scan(held_out,drafts,(target,low,high))
    def chapters(rows):
        return {(r['source'],r['chapter']) for r in rows if r.get('source') and r.get('chapter') is not None}
    # Store identifiers catch the same row selected twice. Surface duplicates
    # in different editions still need to be disclosed as possible leakage.
    originals={row['body'].strip() for row in reference}
    coverage=dict(referenceRows=len(reference),referenceUnits=ref.units,repeatedReferenceRows=repeats,
                  heldOutRows=len(held_out),heldOutUnits=held.units,excludedRows=excluded,
                  referenceBridgedQuotes=ref.bridged,heldOutBridgedQuotes=held.bridged,
                  clippedQuoteWindows=sum(p.clipped or p.open_size is not None for p in windows),
                  sharedChapters=len(chapters(reference)&chapters(held_out)),
                  sharedBodies=sum(row['body'].strip() in originals for row in held_out),
                  targetUnits=target,minimumUnits=low,maximumUnits=high,
                  heldOutWindows=len(windows),windowLengths=_summary(p.units for p in windows),
                  heldOutCoveredUnits=sum(p.units for p in windows))
    limitations=[
        '以中日韩单字与其他文字的词为单位。两个完整草稿共用等长参照区间，留出片段不交叠。',
        'closer 只比较该项距全部参照正文统计值的绝对差。留出段分位数描述样本内波动，不能推出文学质量或因果。',
        '虚词、人称、修辞和引语只计可观察的表面标记。方言、无引号对白和多义词需人工核对。',
        '引语只接续同来源同章节的连续原文段，缺失的标点不补写。引语外人称也可能来自内心话，不能据此判定叙述视角。',
        '题材词命中不含否定和关系判断。连续重合与三、八字词片段包含率只覆盖传入的正文，不能排除改述或模型既有记忆。',
    ]
    if excluded:limitations.append('已排除与参照或其他留出段标识相同的原文段。')
    if coverage['clippedQuoteWindows']:limitations.append('留出窗口截断的已配对引语只计字词占比，不作为完整发言计长度和次数。')
    if coverage['sharedChapters']:limitations.append('两组存在相同来源和章节，不能按独立留出章节解释。')
    if coverage['sharedBodies']:limitations.append('两组存在标识不同、正文完全相同的段落。已保留原文，需核查是否重复入库。')
    if not ref.units:limitations.append('没有可计量的参照正文。')
    if len(windows)<5:limitations.append('可比留出片段少于 5 段，分位数不稳定。')
    output=dict(coverage=coverage,limitations=limitations,
                sources=[dict(title=t,url=u,scope=s) for t,u,s in _REFERENCES])
    metrics=[]
    comparable=bool(ref.units)
    for i,(name,draft) in enumerate(zip(('baseline','result'),drafts)):
        profile=_Profile()
        profile.add(draft)
        metrics.append(profile.values(ref))
        if (not low<=profile.units<=high or
                (ref.units and abs(profile.cjk/profile.units-ref.cjk/ref.units)>.25)):
            comparable=False
        output[name]=dict(units=profile.units,characters=profile.characters,facts=_facts(draft,groups),
                          overlap=dict(reference=ref_echo[i],heldOut=held_echo[i]))
    coverage['comparable']=comparable
    if ref.units and not comparable:limitations.append('稿件长度或计量文字体系差异较大，仅列各项数据。')
    anchor=ref.values(ref)
    measured=[window.values(ref) for window in windows]
    output['dimensions']=[_dimension(spec,anchor,measured,*metrics,comparable) for spec in _FEATURES]
    return output
