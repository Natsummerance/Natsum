"""Local, source-addressable writing observations. No generation or model calls.

Separate register from recurring subject matter (COLING 2018 C18-1238).
Use fixed-window diversity (Covington & McFall, 2010) and distinguish
quote detection from speaker attribution (SIGHAN 2024, paper 1).
Equal line length alone doesn't establish parallelism (NLP4DH 2024, 19).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
import re
from statistics import median
import unicodedata

from .retrieval import CJK, HAN_FOLD, STOP, WORDS, normal


# Token and source locations always refer to the original, unnormalized text.
_LINE=re.compile(r'[\r\n]')
_SENTENCE=re.compile(r'[。．！？!?…؟।\r\n]|\.(?!\d)(?=\s|[”’」』"»]|$)')
_CLAUSE=re.compile(_SENTENCE.pattern+r'|[，,；;：:、—،]')
_PAIRS={'“':'”"＂','‘':"’'",'「':'」','『':'』','«':'»','„':'“”','"':'"＂”','＂':'"＂”',"'":"'’"}
_QUOTATION=re.compile(r'''[“”‘’「」『』«»„"＂']|(?:\r\n?|\n)(?:[ \t　]*(?:\r\n?|\n))*''')
_PERSON={
    '一':set('我 吾 咱 俺 i me my mine we us our ours je moi nous yo nosotros ich wir eu nós'.split()),
    '二':set('你 您 汝 尔 you your yours tu toi vous tú usted du ihr'.split()),
    '三':set('他 她 它 彼 he him his she her hers they them their il elle ils elles él ella ellos ellas er sie'.split()),
}
_PRONOUN={word:person for person,words in _PERSON.items() for word in words}
# Only count literal signals. These are not inferred sentiments, speakers or plot events.
_CUES={
    '转折':re.compile(r'然而|可是|却|卻|但(?:是)?|不过|不過|反而|偏偏|倒是|\b(?:but|yet|however|instead|mais|pero|aber|pourtant)\b',re.I),
    '承接':re.compile(r'于是|於是|随后|隨後|继而|繼而|接着|接著|忽然|片刻|后来|後來|先是|(?:便|遂|又)|\b(?:then|later|afterwards?|meanwhile|puis|ensuite|luego|después|danach)\b',re.I),
    '比拟':re.compile(r'仿佛|彷彿|恍若|如同|宛如|好像|犹如|猶如|好似|恰似|\b(?:as if|as though|like|comme|como|als ob)\b',re.I),
}
_EDGES=set('的了是有就也和与在又一这那为去来着他她它你我把给个都不之于而其也乎者矣也乃曰便')
_FUNCTIONS=STOP|set(_PRONOUN)|set('that into there when been about some this would more just said were have could such only then every than through from with dans pour elle nous leur plus mais tout sous avec comme para este esta cuando sobre después über sich eine nicht auch noch'.split())
_WINDOW=32


def _check(cancel):
    if cancel and cancel():raise InterruptedError('已取消')


@dataclass(frozen=True,slots=True)
class Token:
    key:str
    start:int
    end:int


def _tokens(text):
    end=0
    while match:=WORDS.search(text,end):
        end=match.end()
        if CJK.match(match[0]):
            for i,c in enumerate(match[0],match.start()):
                yield Token(normal(c).translate(HAN_FOLD),i,i+1)
        else:
            # A decomposed accent may split a word into two regex matches.
            # Keep the original span even when NFC shortens the lookup key.
            while end<len(text) and unicodedata.category(text[end]).startswith('M'):
                end+=1
                following=WORDS.match(text,end)
                if following and not CJK.match(following[0]):end=following.end()
            yield Token(normal(text[match.start():end]),match.start(),end)


def keys(text):
    """The exact normalized units used when checking a draft against source passages."""
    return [t.key for t in _tokens(text)]


def quoted_spans(text):
    """Original half-open spans including outer marks, never across blank paragraphs."""
    end=''
    for match in _QUOTATION.finditer(text):
        i,c=match.start(),match[0]
        if c[0] in '\r\n':
            if c not in ('\n','\r','\r\n') or (end and text[start] in "'\"＂"):end=''
            continue
        before=text[i-1] if i else ''
        after=text[i+1:i+2]
        if c in "'’" and before.isalpha() and after.isalpha():
            # CJK letters do not use apostrophes for contractions.
            if not CJK.match(before) and not CJK.match(after):continue
        # A digit followed by a straight mark is often a size in inches or feet.
        # An orphan ending at the start of a chunk must not open a new quote.
        if not end and c in "'\"＂" and (before.isdecimal() or (before and before in '。．！？!?…')):continue
        if c in end:
            if i>start+1 and WORDS.search(text,start+1,i):yield start,i+1
            end=''
        elif c in _PAIRS and (not end or c==text[start] or (before and before in ':：' and c=='“')):
            # Opening the same pair again without a closing mark generally
            # signals a damaged or clipped quote. Recover at the new opening.
            start,end=i,_PAIRS[c]


def _groups(body,tokens,boundary):
    """Half-open token ranges. Never join discontinuous samples."""
    start=0
    for i in range(1,len(tokens)):
        if (tokens[i].start==tokens[i-1].end+1 and body[tokens[i-1].end] in '.,:．，：' and
                tokens[i].key.isdecimal() and tokens[i-1].key.isdecimal()):continue
        if boundary.search(body,tokens[i-1].end,tokens[i].start):
            yield start,i
            start=i
    if tokens:yield start,len(tokens)


def _diversity(tokens,window):
    if len(tokens)<window:return None
    counts=Counter()
    total=0
    for i,t in enumerate(tokens):
        counts[t.key]+=1
        if i>=window:
            old=tokens[i-window].key
            counts[old]-=1
            if not counts[old]:del counts[old]
        if i>=window-1:total+=len(counts)
    return total/(window*(len(tokens)-window+1))


class _Passage:
    def __init__(self,row):
        self.row=row
        self.body=row['body']
        self.tokens=list(_tokens(self.body))
        self.sentences=list(_groups(self.body,self.tokens,_SENTENCE))
        self.lines=list(_groups(self.body,self.tokens,_LINE))
        self.clauses=list(_groups(self.body,self.tokens,_CLAUSE))
        measures=Counter(b-a for a,b in self.clauses)
        # A printed line may contain two balanced half-lines. Keep their
        # boundaries when the same short measure recurs several times.
        self.regular=any(4<=n<=12 and count>=max(3,.6*len(self.clauses)) for n,count in measures.items())
        self.verses=set(self.clauses if self.regular else self.lines if len(self.lines)>=3 else ())
        self.quotes=list(quoted_spans(self.body))
        self.quote_sizes=[0]*len(self.quotes)
        self.voices=[]
        self.quoted=0
        self.cues=[]
        german=any(t.key in {'ich','wir','das','der','den','und','bist','hast','ist','mir','dich','dass','nicht'}
                   for t in self.tokens)
        n=0
        for t in self.tokens:
            while n<len(self.quotes) and self.quotes[n][1]<=t.start:n+=1
            if n<len(self.quotes) and self.quotes[n][0]<=t.start:
                self.quoted+=1
                self.quote_sizes[n]+=1
            elif t.key in _PRONOUN:
                # In French "du" is usually an article, and "US" often names
                # a country. Do not turn those into changes of viewpoint.
                if t.key=='du' and not german:continue
                if t.key=='us' and self.body[t.start:t.end]=='US':continue
                self.voices.append((_PRONOUN[t.key],t))
        for label,pattern in _CUES.items():
            for m in pattern.finditer(self.body):self.cues.append((label,m))
        self.cues.sort(key=lambda pair:pair[1].start())

    def source(self):
        return self.row.get('source') or self.row.get('title') or self.row.get('ref')

    def example(self,feature,start,end):
        if end-start>76:end=start+76
        room=76-(end-start)
        left=max(0,min(start-room//2,len(self.body)-76))
        right=min(len(self.body),left+76)
        return _quote(self,feature,left,right)


def _quote(part,feature,start,end):
    row=part.row
    return dict(ref=row.get('ref',''),title=row.get('title','')[:90],location=row.get('location','')[:90],
                feature=feature,start=start,end=end,excerpt=part.body[start:end])


def _percent(count,total):
    return f'{count/total:.0%}' if total else '无'


def _size(n):
    return f'{n:g}'


def _representative(candidates,label):
    """Prefer a central occurrence over an opening-page or OCR artefact."""
    values=list(candidates)
    center=len(values)//2
    for distance in range(len(values)):
        i=center+(distance//2 if distance%2==0 else -(distance+1)//2)
        part,start,end=values[i]
        if not re.search('[\ufffd□]',part.body[max(0,start-76):end+76]):break
    return part.example(label,start,end)


def _motif(parts,cancel):
    """Look for repeated strings in distinct contexts, not a theme classifier."""
    seen={}
    recurring={}
    contexts=set()
    for part in parts:
        _check(cancel)
        words=part.tokens
        for lo,hi in part.sentences:
            context=tuple(t.key for t in words[lo:hi])
            if context in contexts:continue
            contexts.add(context)
            present=set()
            for i in range(lo,hi):
                first=words[i]
                cjk=bool(CJK.match(first.key))
                if not first.key.isalpha():continue
                if cjk and first.key in _EDGES:continue
                if not cjk and (first.key in _FUNCTIONS or len(first.key)<4):continue
                for j in range(i,min(hi,i+(4 if cjk else 2))):
                    last=words[j]
                    if j>i:
                        gap=part.body[words[j-1].end:last.start]
                        if gap.strip() or cjk!=bool(CJK.match(last.key)) or not last.key.isalpha():break
                    if cjk and (i==j or last.key in _EDGES):continue
                    if not cjk and last.key in _FUNCTIONS:continue
                    key=context[i-lo:j-lo+1]
                    if key in present:continue
                    present.add(key)
                    item=(part,first.start,last.end)
                    if key not in seen:
                        seen[key]=item
                        continue
                    initial=seen[key]
                    count,other=recurring.get(key,(1,initial))
                    if other[0].source()==initial[0].source():other=item
                    recurring[key]=(count+1,other)
    if not recurring:return None
    def rank(key):
        count,other=recurring[key]
        original=seen[key]
        return (count*(1+.18*(len(key)-1)),original[0].source()!=other[0].source(),len(key))
    key=max(recurring,key=rank)
    count,other=recurring[key]
    original=seen[key]
    term=original[0].body[original[1]:original[2]]
    return term,count,original,other


def _metrics(stats):
    """Stable numeric observations. Missing measurements are distinct from a measured zero."""
    return dict(unit=stats.get('unit',''),units=stats.get('words',0),sentenceCount=stats.get('count',0),
                medianSentence=stats.get('middle'),p25Sentence=stats.get('q1'),p75Sentence=stats.get('q3'),
                medianClause=stats.get('clause'),lineCount=stats.get('lines',0),
                quoteCount=stats.get('quotes',0),quotedUnits=stats.get('quoted',0),
                quotedShare=stats.get('quoteRatio'),medianQuote=stats.get('medianQuote'),
                interwovenQuotes=stats.get('interwoven',0),
                lexicalDiversity=stats.get('variety'),window=stats.get('window'),
                personMarkers=dict(stats.get('voices',{})),cueCounts=dict(stats.get('cues',{})),
                adjacentPairs=stats.get('pairs',0),equalPairs=stats.get('equal',0),
                echoPairs=stats.get('echo',0),doubles=stats.get('doubles',0))


def _measure_pattern(parts):
    """Find recurring clause lengths without assuming verse, meter or rhyme.

    Many editions print two verse lines together. Compare actual punctuation
    and line breaks, counting identical extracts at most once. Mixed corpora
    and fragments without a strong common form receive no prescribed shape.
    """
    if len(parts)<3:return None
    layouts=Counter()
    seen=set()
    for part in parts:
        cuts=part.clauses
        # Ignore clipped, long or numeric passages as models of short forms.
        if not 3<=len(cuts)<=16 or len(part.tokens)>224:continue
        if any(t.key.isdecimal() for t in part.tokens):continue
        lengths=tuple(b-a for a,b in cuts)
        if min(lengths)<2 or max(lengths)>16:continue
        identity=tuple(t.key for t in part.tokens)
        if identity not in seen:
            layouts[lengths]+=1
            seen.add(identity)
    if not layouts:return None
    pattern,count=layouts.most_common(1)[0]
    if count<max(3,.6*len(parts)):return None
    return dict(passages=count,lengths=list(pattern))


def _profile(parts,cancel,window):
    words=sum(len(p.tokens) for p in parts)
    cjk=sum(bool(CJK.match(t.key)) for p in parts for t in p.tokens)
    unit='字' if cjk==words else '词' if not cjk else '字词'
    observations={}
    examples=defaultdict(list)
    stats=dict(words=words,unit=unit,cjk=cjk/max(1,words),lines=sum(len(p.lines) for p in parts),window=window)
    sentences=[(end-start,p,start,end) for p in parts for start,end in p.sentences]
    lengths=sorted(n for n,*_ in sentences)
    if not lengths:return stats,observations,examples
    middle=median(lengths)
    q1,q3=(lengths[round((len(lengths)-1)*f)] for f in (.25,.75))
    stats.update(middle=middle,q1=q1,q3=q3,count=len(lengths))
    stats['longest']=max(range(len(sentences)),key=lambda i:sentences[i][0])+1
    med_clause=median(b-a for p in parts for a,b in p.clauses)
    stats['clause']=med_clause
    observations['rhythm']=[f'{len(lengths)} 句，句长中位 {_size(middle)} {unit}，中间一半 {q1}–{q3} {unit}',
                            f'分句中位 {_size(med_clause)} {unit}']
    typical=min(lengths,key=lambda n:abs(n-middle))
    cases=((p,p.tokens[a].start,p.tokens[b-1].end) for n,p,a,b in sentences if n==typical)
    examples['rhythm'].append(_representative(cases,f'{typical} {unit}句'))
    diversity=[]
    for p in parts:
        value=_diversity(p.tokens,window)
        if value is not None:diversity.append((value,p))
    if diversity:
        ratio=median(v for v,_ in diversity)
        stats['variety']=ratio
        observations['lexicon']=[f'每 {window} {unit}滑窗的平均不重复比例，{len(diversity)} 段中位 {ratio:.0%}']
        _,p=min(diversity,key=lambda pair:abs(pair[0]-ratio))
        examples['lexicon'].append(p.example('用词取样',0,p.tokens[window-1].end))
    # Position matters. A common sentence ending and an adjacent repetition
    # are different, even when they use the same vocabulary.
    endings=Counter(p.tokens[b-1].key for n,p,a,b in sentences if n>=3)
    if endings:
        last,hits=endings.most_common(1)[0]
        if hits>=max(3,.12*len(sentences)) and last.isalpha() and len(last)<=16:
            cases=[(p,p.tokens[b-1].start,p.tokens[b-1].end) for n,p,a,b in sentences
                   if n>=3 and p.tokens[b-1].key==last]
            p,start,end=cases[0]
            ending=p.body[start:end]
            observations.setdefault('lexicon',[]).append(f'{hits} 句收在「{ending}」')
            examples['lexicon']=[_representative(cases,'句尾复现')]
    repeated=[]
    for p in parts:
        for t,adjacent in zip(p.tokens,p.tokens[1:]):
            if t.key==adjacent.key and t.key.isalpha() and not p.body[t.end:adjacent.start].strip(' \t'):
                repeated.append((p,t.start,adjacent.end))
    stats['doubles']=doubles=len(repeated)
    if doubles>=2:
        observations.setdefault('lexicon',[]).append(f'相邻重复的字词有 {doubles} 处')
        examples['lexicon'].append(_representative(repeated,'相邻重复'))
    voices=Counter(person for p in parts for person,_ in p.voices)
    stats['voices']=voices
    if voices:
        detail='、'.join(f'第{k}人称 {n}' for k,n in voices.most_common())
        observations['narration']=[f'引语外的人称标记共 {sum(voices.values())} 处，{detail}']
        leading=voices.most_common(1)[0][0]
        stats['person']=leading,sum(voices.values()),voices[leading]/sum(voices.values())
        cases=((p,t.start,t.end) for p in parts for person,t in p.voices if person==leading)
        examples['narration'].append(_representative(cases,f'引语外第{leading}人称'))
    speech=sum(p.quoted for p in parts)
    quote_count=sum(len(p.quotes) for p in parts)
    stats.update(quoteRatio=speech/words,quotes=quote_count,quoted=speech)
    observations['dialogue']=[f'{quote_count} 处成对引语，占{unit}数 {_percent(speech,words)}']
    if quote_count:
        stats['medianQuote']=median(n for p in parts for n in p.quote_sizes)
        observations['dialogue'].append(f"引语长度中位 {_size(stats['medianQuote'])} {unit}")
        positions=Counter()
        positions_seen=defaultdict(list)
        for p in parts:
            cursor=0
            for lo,hi in p.quotes:
                start=max(cursor,p.body.rfind('\n',cursor,lo)+1)
                if WORDS.search(p.body,start,lo):
                    # A long narrative between two speeches is not a brief
                    # interjection. Require a visible bridge in a single sentence.
                    bridge=cursor and start==cursor and lo-start<=58 and not _SENTENCE.search(p.body,start,lo)
                    label='引语间夹叙' if bridge else '叙述接引语'
                else:label='引语起行或连用'
                positions[label]+=1
                left=cursor-1 if label=='引语间夹叙' else lo
                positions_seen[label].append((p,left,min(lo+8,hi)))
                cursor=hi
        label,n=positions.most_common(1)[0]
        observations['dialogue'].append(f'{label} {n} 处')
        stats['interwoven']=positions['引语间夹叙']
        if stats['interwoven'] and label!='引语间夹叙':
            observations['dialogue'].append(f"引语间夹叙 {stats['interwoven']} 处")
            label='引语间夹叙'
        examples['dialogue'].append(_representative(positions_seen[label],label))
    if any(p.cues for p in parts):
        counts=Counter(label for p in parts for label,m in p.cues)
        forms=Counter(m[0] for p in parts for _,m in p.cues)
        details='、'.join(f'{label} {n} 处' for label,n in counts.most_common())
        observations['devices']=[f'字面标记有{details}','出现形式 '+'、'.join(w for w,n in forms.most_common(4))]
        for label in counts:
            cases=((p,m.start(),m.end()) for p in parts for k,m in p.cues if k==label)
            examples['devices'].append(_representative(cases,label+'标记'))
        stats['cues']=counts

    # Line breaks in poetry and punctuation in prose give complementary
    # signals. Neither establishes semantic parallelism or rhyme.
    lines=[b-a for p in parts for a,b in p.lines if len(p.lines)>1]
    equal=pairs=echo=0
    forms=defaultdict(list)
    for p in parts:
        _check(cancel)
        cuts=p.lines if not p.regular and len(p.lines)>=3 and median(b-a for a,b in p.lines)<=20 else p.clauses
        for (a,b),(c,d) in zip(cuts,cuts[1:]):
            if min(b-a,d-c)<3:continue
            pairs+=1
            start,stop=p.tokens[a].start,p.tokens[d-1].end
            if b-a==d-c:
                equal+=1
                forms['等长'].append((p,start,stop))
            width=2 if CJK.match(p.tokens[a].key) else 1
            if all(p.tokens[a+i].key==p.tokens[c+i].key for i in range(width)):
                echo+=1
                forms['首部复现'].append((p,start,stop))
    layout=[]
    if pattern:=_measure_pattern(parts):
        stats['clauseLayout']=pattern
        lengths=pattern['lengths']
        measure=(f'每句 {lengths[0]} {unit}' if len(set(lengths))==1 else
                 '长度依次为 '+'、'.join(map(str,lengths))+' '+unit)
        layout.append(f"{pattern['passages']} 段各有 {len(lengths)} 个分句，{measure}")
    if lines:layout.append(f'有换行的样本共 {len(lines)} 行，行长中位 {_size(median(lines))} {unit}')
    if pairs:
        layout.append(f'{pairs} 对相邻行或分句中，{equal} 对等长，{echo} 对首部复现')
        stats.update(pairs=pairs,equal=equal,echo=echo)
    if layout:observations['form']=layout
    if forms:
        feature='首部复现' if echo else '等长'
        examples['form'].append(_representative(forms[feature],feature))

    # A progression can only be inferred within one ordered source. Never
    # manufacture a continuous plot by sorting unrelated works together.
    by_source=defaultdict(list)
    for p in parts:
        if p.row.get('source') and type(p.row.get('seq'))==int:by_source[p.source()].append(p)
    group=max(by_source.values(),key=len,default=[])
    if len(group)>=6:
        group.sort(key=lambda p:p.row['seq'])
        chunk=len(group)//3
        movement=[]
        for label,section in [('前',group[:chunk]),('后',group[-chunk:])]:
            ratio=sum(p.quoted for p in section)/sum(len(p.tokens) for p in section)
            length=median(b-a for p in section for a,b in p.sentences)
            movement.append(f'{label} {chunk} 段句长中位 {_size(length)} {unit}，引语 {ratio:.0%}')
            p=min(section,key=lambda x:abs(x.quoted/len(x.tokens)-ratio))
            examples['progression'].append(p.example(label+'段取样',0,50))
        observations['progression']=['同一来源按原顺序取样',*movement]
    motif=_motif(parts,cancel)
    if motif:
        term,count,first,last=motif
        observations['recurrence']=[f'「{term[:36]}」见于 {count} 个不同句段，可核对两处语境']
        for p,start,end in (first,last):
            examples['recurrence'].append(p.example('复现词组',start,end))
    return stats,observations,examples


def _automaton(tokens):
    """Suffix automaton over draft tokens. End positions recover original offsets."""
    transitions=[{}]
    links=[-1]
    lengths=[0]
    ends=[-1]
    last=0
    for i,t in enumerate(tokens):
        c=t.key
        current=len(links)
        transitions.append({})
        lengths.append(lengths[last]+1)
        ends.append(i)
        links.append(0)
        p=last
        while p>=0 and c not in transitions[p]:
            transitions[p][c]=current
            p=links[p]
        if p>=0:
            q=transitions[p][c]
            if lengths[p]+1==lengths[q]:
                links[current]=q
            else:
                clone=len(links)
                transitions.append(transitions[q].copy())
                lengths.append(lengths[p]+1)
                ends.append(ends[q])
                links.append(links[q])
                while p>=0 and transitions[p].get(c)==q:
                    transitions[p][c]=clone
                    p=links[p]
                links[current]=links[q]=clone
        last=current
    return transitions,links,lengths,ends


def _consecutive(left,right):
    a,b=left.row,right.row
    return (a.get('source') and a['source']==b.get('source') and type(a.get('seq'))==int
            and a['seq']+1==b.get('seq') and a.get('section')==b.get('section')
            and a.get('chapter')==b.get('chapter'))


def _overlap(parts,draft,unit,cancel):
    """Check exact normalized runs with no fabricated links across skipped rows."""
    tokens=draft.tokens
    transitions,links,lengths,ends=_automaton(tokens)
    longest=length=state=checked=0
    best={}
    east=[0]
    for t in tokens:east.append(east[-1]+int(bool(CJK.match(t.key))))
    def remember(verse=None):
        nonlocal longest
        longest=max(longest,length)
        size=verse if verse is not None else length
        if size<5 or size>length:return
        end=ends[state]+1
        start=end-size
        source,lo=history[-size]
        last,hi=history[-1]
        short=size<(12 if east[end]-east[start]>=size/2 else 7)
        if short and not (source is last and (lo,hi+1) in source.verses):return
        if start not in best or best[start][0]<size:
            best[start]=(size,source,lo,last,hi,short)
    history=[]
    previous=None
    for part in parts:
        _check(cancel)
        if not part.tokens:continue
        checked+=1
        if previous and not _consecutive(previous,part):
            remember()
            state=length=0
            history=[]
        verse_ends={b-1:b-a for a,b in part.verses if 5<=b-a<12}
        for i,t in enumerate(part.tokens):
            if t.key not in transitions[state]:remember()
            while state and t.key not in transitions[state]:
                state=links[state]
                length=lengths[state]
            if t.key in transitions[state]:
                state=transitions[state][t.key]
                length+=1
            history.append((part,i))
            if i in verse_ends:remember(verse_ends[i])
        if len(history)>2*len(tokens):del history[:-len(tokens)]
        previous=part
    remember()
    matches=[]
    for start,(size,source,lo,last,hi,short) in sorted(best.items(),key=lambda pair:(-pair[1][0],pair[0])):
        begin,end=tokens[start].start,tokens[start+size-1].end
        if any(begin<m['draftEnd'] and m['draftStart']<end for m in matches):continue
        a=source.tokens[lo].start
        b=last.tokens[hi].end if source is last else source.tokens[-1].end
        match=_quote(source,'整行或分句重合' if short else '连续重合',a,min(b,a+76))
        final=last.tokens[hi].end
        match.update(draftStart=begin,draftEnd=end,length=size,sourceStart=a,sourceEnd=final)
        if source is not last:
            match['endRef']=last.row.get('ref','')
            match['endEvidence']=_quote(last,'重合末段',max(last.tokens[0].start,final-76),final)
        matches.append(match)
        if len(matches)==4:break
    return dict(checked=bool(checked and tokens),checkedPassages=checked,longestRun=longest,unit=unit,matches=matches,
                scope='仅比对传入的正文段。忽略标点、大小写和可归并的简繁差异，不判定改述或抄袭。')


def _ordered(parts,checks,seen,cancel):
    """Sort lightweight rows first. Extra checks never enter the style sample."""
    rows=[(part.row,part) for part in parts]
    for row in checks:
        _check(cancel)
        ref=row.get('ref') or row.get('cid')
        if not row.get('body') or (ref and ref in seen):continue
        if ref:seen.add(ref)
        rows.append((row,None))
    def order(pair):
        row,_=pair
        return row.get('source') or '',row['seq'] if type(row.get('seq'))==int else -1
    for row,part in sorted(rows,key=order):
        _check(cancel)
        yield part or _Passage(row)


_LABELS={
    'rhythm':'句读与节奏','lexicon':'用词变化','narration':'叙述人称','dialogue':'引语与叙述',
    'devices':'转承与比拟','form':'行句与复沓','progression':'段落推进','recurrence':'母题线索',
}


def _guidance(stats,observations,comparison,overlap,review):
    moves=[]
    if overlap and overlap['matches']:
        longest=overlap['matches'][0]
        moves.append(f"先复查草稿第 {longest['draftStart']+1}–{longest['draftEnd']} 字符的重合处。"
                     '保留自己的情节和事实，从动作顺序与观察角度重写，直接引用则标明出处。')
    if review is not None:
        # Never append generic rewrites to a set of measured differences.
        # A draft inside the ordinary range needs no mechanical correction.
        moves.extend(row['action'] for row in review['differences'])
        return moves
    # A few dates or foreign names cannot make two otherwise comparable
    # CJK passages incomparable. Avoid comparing word and character counts.
    comparable=comparison and abs(stats['cjk']-comparison['cjk'])<.2
    if comparable and stats['count']>=4:
        if comparison['middle']>max(stats['q3'],stats['middle']*1.4):
            moves.append(f"草稿句长偏高。试在第 {comparison['longest']} 句中划分动作和后果，给转折留一次停顿。")
        elif comparison['count']>=2 and comparison['middle']<min(stats['q1'],stats['middle']*.7):
            moves.append('草稿短句偏密。试把同一动作的几步并入一句，在视线转移处断开。')
        if 'variety' in stats and 'variety' in comparison and comparison['variety']<stats['variety']-.12:
            moves.append('草稿局部用词重复较多。保留有意的复沓，把其余重复解释换成具体动作。')
    if comparison:
        gap=stats['quoteRatio']-comparison['quoteRatio']
        if stats.get('interwoven',0)>=max(2,.2*stats['quotes']) and not comparison.get('interwoven'):
            moves.append('样本常在两段引语间夹叙。试把一轮对白在语气改变处断开，中间接一个动作。')
        elif (comparable and stats['quotes']>=4 and comparison['quotes']>=2 and
              comparison['medianQuote']>max(stats['medianQuote']*1.6,stats['medianQuote']+2)):
            moves.append('草稿单轮引语较长。试将一次长解释拆成追问和回应，给两人的语气各留一个落点。')
        elif gap>.15 and stats['quotes']>=2:
            moves.append('草稿引语较少。选一处人物意图的说明，试让人物以自己的话提出，再用动作回应。')
        elif gap<-.15 and stats['words']>=80:
            moves.append('草稿引语较密。把一轮重复问答改由叙述或人物动作推进。')
        if ('person' in stats and stats['person'][1]>=4 and stats['person'][2]>=.7 and
                'person' in comparison and stats['person'][0]!=comparison['person'][0]):
            moves.append('引语外的人称标记不同。先确定谁在观察，逐句核对这个人能看到和知道什么。')
    if stats.get('pairs',0)>=2 and stats.get('equal',0)>=.6*stats['pairs']:
        moves.append('试把一对相邻行或分句写得等长，让后一句换一个物象或转折，再朗读核对停顿。')
    if stats.get('echo',0)>=max(2,.1*stats.get('pairs',0)):
        moves.append('可让两行共用相同的起句结构，在后半行改变动作或方向。')
    if stats.get('doubles',0)>=max(3,.01*stats['words']) and not comparison.get('doubles'):
        moves.append('核对相邻重复是称谓、习惯用语还是有意放慢语气，再选一处试读重复与省略两版。')
    if 'progression' in observations:
        moves.append('对照同一来源的前后段长短和引语比例，找出哪些节奏延续到了场景转换之后。')
    if 'recurrence' in observations:
        moves.append('比较复现词组的两处语境。为新情节挑一个自己的细节，让它再次出现时带出变化。')
    if stats.get('cues',{}).get('比拟',0)>=max(2,.01*stats['count']):
        moves.append('核对比拟两端共享的质感或动作，再从新场景中另选喻体。')
    if not comparison and stats['quotes']>=2:
        moves.append('参考引语与叙述交接的位置，试用一句动作把两轮话隔开。')
    if not moves and stats['count']>=3:
        moves.append('对照例句的分句停顿，在新情节里试写长短两版，选更贴合动作节奏的一版。')
    return moves[:5]


def analyze(samples,*,draft='',checks=(),cancel=None):
    """Describe selected store.quote rows. Extra rows are used only for draft overlap."""
    if not isinstance(draft,str):raise ValueError('草稿须为文本')
    _check(cancel)
    parts=[]
    seen=set()
    for row in samples:
        _check(cancel)
        if not row.get('body'):continue
        ref=row.get('ref') or row.get('cid')
        if ref and ref in seen:continue
        if ref:seen.add(ref)
        part=_Passage(row)
        if part.tokens:parts.append(part)
    result=dict(sampledPassages=len(parts),sampledSources=len({p.source() for p in parts}),
                characters=sum(sum(not c.isspace() for c in p.body) for p in parts),dimensions=[],guidance=[],
                stats=_metrics({}))
    candidate=_Passage(dict(body=draft)) if draft.strip() else None
    if candidate and not candidate.tokens:candidate=None
    typical=median(len(p.tokens) for p in parts) if parts else _WINDOW
    window=_WINDOW if typical>=_WINDOW else 16
    comparison={}
    other={}
    if candidate:
        comparison,other,_=_profile([candidate],cancel,window)
        result['draftStats']=_metrics(comparison)
        overlap=_overlap(_ordered(parts,checks,seen,cancel),candidate,comparison['unit'],cancel)
        overlap['additionalPassages']=overlap['checkedPassages']-len(parts)
        result['overlap']=overlap
    if not parts:
        result['guidance']=['所选范围没有可分析的正文，请选择含正文的章节或来源。']
        return result
    stats,observations,examples=_profile(parts,cancel,window)
    result['stats']=_metrics(stats)
    if pattern:=stats.get('clauseLayout'):
        result['clauseLayout']=dict(pattern)
        if candidate:
            lengths=[b-a for a,b in candidate.clauses]
            result['clauseLayout'].update(draftLengths=lengths[:16],draftClauses=len(lengths),
                                          aligned=pattern['lengths']==lengths)
    from .sequences import profile
    result['sequences']=profile(parts,cancel)
    for key,label in _LABELS.items():
        if key not in observations and key not in other:continue
        item=dict(key=key,label=label,observations=observations.get(key,[]),examples=examples.get(key,[]))
        if candidate:item['draft']=other.get(key,[])
        result['dimensions'].append(item)
    if candidate:
        from .revision import compare,continuity
        review=compare(parts,candidate,lambda:_check(cancel))
        if trails:=continuity(candidate,lambda:_check(cancel)):
            result['continuity']=trails
        if review is not None:result['comparison']=review
    # Do not fall back to pooled thresholds when ample text was present
    # but it did not contain enough distinct comparable scenes.
    review=result.get('comparison')
    if candidate and review is None and len(candidate.tokens)>=96 and len(parts)>=6:
        review={'differences':[]}
    if candidate and abs(stats['cjk']-comparison['cjk'])>=.2:
        review={'differences':[]}
    result['guidance']=_guidance(stats,observations,comparison,result.get('overlap'),review)
    if candidate and pattern:
        form=result['clauseLayout']
        if not form['aligned'] and form['draftClauses']<=16:
            if form['draftClauses']!=len(pattern['lengths']):
                review=f"草稿有 {form['draftClauses']} 个分句，样本中常见 {len(pattern['lengths'])} 个。"
            else:
                index=next(i for i,n in enumerate(pattern['lengths']) if n!=form['draftLengths'][i])
                review=(f"第 {index+1} 个分句有 {form['draftLengths'][index]} {comparison['unit']}，"
                        f"样本中常见 {pattern['lengths'][index]} {stats['unit']}。")
            if abs(stats['cjk']-comparison['cjk'])<.2:
                result['guidance'].insert(int(bool(result['overlap']['matches'])),review+'按需要核对断句。')
                del result['guidance'][5:]
    result['basis']='按取样段统计。中日韩文字逐字计，其余按词计。引语和修辞只计可见标记。'
    _check(cancel)
    return result
