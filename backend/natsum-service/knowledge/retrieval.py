"""Hybrid retrieval with structural navigation. Results always resolve to original text."""
from __future__ import annotations

from collections import Counter, defaultdict
import heapq
import math
import operator
from pathlib import Path
from statistics import median
import re
import unicodedata

from .neural import embedding_body, prefix

WORDS = re.compile(r'[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002ffff\u3040-\u30ff\uac00-\ud7af]+|[^\W_]+',re.UNICODE)
CJK = re.compile(r'[\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002ffff\u3040-\u30ff\uac00-\ud7af]')
STOP = frozenset((
    '的是 了的 一个 什么 为什么 么样 哪个 我们 你们 他们 他的 她的 它的 关于 如何 请问 这个 '
    '小说 知识 识库 一下 以及 进行 所有 哪些 里面 有关 可以 告诉 根据 原文 资料 中的 参考 是谁 '
    '时候 谁是 在哪 哪里 谁的 找到 是否 是什 多少 几个 何时 这是 那个 么的 哪种 还是 怎样 '
    'the is and of to in for what when how why a an by as at which with it was this from then where '
    'who many much please tell about on does did do has had were are whose there me could would can'
).split())
QUESTION = re.compile(r'请问|为什么|(?:是|有)?多少(?:个)?|(?:是|有)?几[个次种年天]|是?什么(?:样的?)?|是谁的?|谁的|谁是|哪(?:个|些|种|位|里)|何时|怎么办|怎么样?|如何')
QUOTED = re.compile(r'["“‘「『《\x60]([^"”’」』》\x60]{2,128})["”’」』》\x60]')
BRIDGE = re.compile(r'谁|线索|伏笔|前后|关联|影响|变化|联系|关系|后来|真相|为什么|动机|因果|传给|结局|如何|\b(?:why|who|link|after|changed?|eventually|cause)\b',re.I)
GLOBAL = re.compile(r'全书|整本|整篇|各章节|全部来源|整体|概览|大纲|主要内容|概括全文|章节梗概|overview|summari[sz]e (?:the |this )?(?:book|novel|collection)',re.I)
TIME = re.compile(r'时间线|按(?:时间|章节|先后)顺序|timeline|chronolog',re.I)
STYLE = re.compile(r'写法|文风|风格|修辞|笔法|句式|文笔|叙事节奏|写作手法|\b(?:style|diction|prose)\b',re.I)
DOT = getattr(math,'sumprod',lambda a,b:sum(map(operator.mul,a,b)))
MODES=('answer','quote','overview','timeline','style','connections')


def normal(text):
    return unicodedata.normalize('NFKC',text).casefold()


def _han_table():
    # Unicode 17.0, kSimplifiedVariant from unicode-org/unicodetools.
    # Fold only unambiguous one-to-one destinations in the *search index*.
    # Source text, exact quotes, titles, identifiers and provider URLs never change.
    result={}
    variants={}
    for line in Path(__file__).with_name('kSimplifiedVariant.txt').read_text('utf-8').splitlines():
        source,*targets=line.split()
        # A chapter index can choose either a character or its alternative
        # (e.g. 復 or 复). Only compare those when selecting a display heading.
        if len(targets)==2 and 'U+'+source in targets:
            variant=next(t for t in targets if t!='U+'+source)
            variants[int(source,16)]=int(variant[2:],16)
        if len(targets)!=1:continue
        first,_,last=source.partition('..')
        target=int(targets[0][2:],16)
        for code in range(int(first,16),int(last or first,16)+1):
            if code!=target:result[code]=target
    return result,result|variants


HAN_FOLD,HEADING_FOLD=_han_table()


def terms(text,*,index=False):
    value=normal(text)
    if not value.isascii():value=value.translate(HAN_FOLD)
    for word in WORDS.findall(value):
        if not CJK.match(word):
            # Split very long tokens; never send unbounded literals to SQLite.
            if index or word not in STOP:
                yield word[:90]
        else:
            if index or len(word)==1:
                yield from word
            for i in range(1,len(word)):
                key=word[i-1:i+1]
                if index or key not in STOP:
                    yield key


def tokenize(text):
    return ' '.join(terms(text,index=True))


def query_terms(query,cap=48):
    quoted=[w for phrase in QUOTED.findall(query) for w in terms(phrase)]
    # Tokenize around question phrases. A cross-boundary bigram such as
    # “的老” in “谁的老师” otherwise acts like an exact rare entity.
    core=QUESTION.sub(' ',normal(query).translate(HAN_FOLD))
    parts=[w for w in terms(core) if len(w)!=1 or w not in '的他她它了在有是和与吗呢']
    words=list(dict.fromkeys([*quoted,*parts]))
    if len(words)>cap:
        words=words[:cap//2]+words[-(cap//2):]
    return words


# A source may describe a relationship from either person's perspective.
# These are search terms only. Do not create facts or links between people.
_ROLE_PAIRS=(
    ('老师 教师 导师 师长 恩师 夫子 师父 师傅', '学生 学徒 弟子 门生 徒弟 徒儿'),
    ('母亲 父亲 爹娘 父母 生母 生父 娘亲', '孩子 儿女 儿子 女儿 子女 长子 次子 长女'),
    ('祖父 祖母 爷爷 奶奶', '孙子 孙女'),
    ('哥哥 姐姐 兄长 兄姐 长兄 长姐', '弟弟 妹妹 弟妹'),
    ('丈夫 夫君 夫婿 相公', '妻子 夫人 娘子 太太'),
    ('上级 上司 上官 首领', '下属 部下 属下 手下'),
    ('雇主 雇佣 老板 东家', '雇员 员工 伙计'),
)
_INVERSE={word:tuple(other.split()) for left,right in _ROLE_PAIRS
          for roles,other in ((left,right),(right,left)) for word in roles.split()}


def match_span(query,body):
    """Code-point offsets in original text for a desktop result, never a rewritten quote."""
    query=query.strip()
    if not query:return None
    def fold(text):
        return normal(text).translate(HAN_FOLD)
    text=fold(body)
    key=fold(query.strip('‘’“”「」"'))
    choices=[fold(p) for p in QUOTED.findall(query)]+[key]
    candidates=[(len(word),-text.find(word)) for word in choices if word and word in text]
    if not candidates:
        # Center the preview where distinct terms occur together. The first
        # mention (often a title or running header) may be far from the answer.
        tokens=[word for word in query_terms(query) if len(word)>=2 and word in text]
        if not tokens:return None
        best=None
        for rank,token in enumerate(tokens):
            pos=text.find(token)
            while pos>=0:
                size=len(token)
                if CJK.match(token):
                    origin=key.find(token)
                    while (origin>=0 and size<64 and origin+size<len(key) and pos+size<len(text)
                           and key[origin+size]==text[pos+size] and CJK.match(text[pos+size])):
                        size+=1
                near=text[max(0,pos-26):pos+size+26]
                close=text[max(0,pos-9):pos+size+9]
                support=sum((word in near)+(word in close) for word in tokens)
                score=(support,min(size,20),-rank,-pos)
                if best is None or score>best:
                    best=score
                    start,length=pos,size
                if len(tokens)==1:break
                pos=text.find(token,pos+1)
        size=length
    else:
        size,negative=max(candidates)
        start=-negative
    # NFKC and case folding can expand a glyph. Never guess where a match
    # belongs when a composed code point spans multiple original characters.
    folded=[fold(c) for c in body]
    if ''.join(folded)!=text:return None
    offsets=[i for i,s in enumerate(folded) for _ in s]
    return [offsets[start],offsets[start+size-1]+1]


def _relationship(query):
    text=normal(query).translate(HAN_FOLD)
    match=re.search(r'([\u3400-\u9fff]{2,16})(?:是(?:谁|哪位人物)的|给谁当过)([\u3400-\u9fff]{2})',text)
    if not match or match[2] not in _INVERSE:
        return (),()
    person=match[1].removeprefix('请问')
    # Chinese fiction often switches from a full name to the given name.
    anchors=(person,person[-2:]) if len(person)>2 else (person,)
    return anchors,_INVERSE[match[2]]


def mode_for(query):
    folded=normal(query).translate(HAN_FOLD)
    for pattern,mode in ((TIME,'timeline'),(STYLE,'style'),(GLOBAL,'overview'),(BRIDGE,'connections')):
        if pattern.search(folded):return mode
    return 'answer'


def _where(book,sources,start,end):
    if start is not None and end is not None and type(start)==type(end)==int and start>end:
        raise ValueError('结束章节须不小于起始章节')
    condition='s.book=?'
    args=[book]
    if sources:
        condition+=' AND s.id IN ('+','.join('?'*len(sources))+')'
        args+=sources
    for value,op in ((start,'>='),(end,'<=')):
        if value is None:continue
        if type(value)!=int or value<0:raise ValueError('章节序号无效')
        condition+=' AND coalesce(c.chapter,c.section)'+op+'?'
        args.append(value)
    return condition,args


def lexical(db,fts,where,params,keys,limit=96):
    if not keys:return []
    if fts:
        expr=' OR '.join('"'+w.replace('"','""')+'"' for w in keys)
        rows=db.execute('SELECT c.idx,bm25(lex,0.38,0.8,1.0) AS score FROM lex '
             'JOIN chunks c ON c.idx=lex.rowid JOIN sources s ON s.id=c.source WHERE lex MATCH ? AND '+
             where+' ORDER BY score,c.idx LIMIT ?',[expr,*params,limit])
    else:
        rows=db.execute('SELECT c.idx,count(*)+0.1*sum(min(t.tf,5)) AS score FROM terms t '
             'JOIN chunks c ON c.idx=t.idx JOIN sources s ON s.id=c.source WHERE t.t IN ('+
             ','.join('?'*len(keys))+') AND '+where+' GROUP BY c.idx ORDER BY score DESC,c.idx LIMIT ?',
             [*keys,*params,limit])
    return [x[0] for x in rows]


def _similarity(blob,query):
    # A single-vector index is the first (and most common) case. With
    # multiple views, score the best window, never duplicate its citation.
    size=len(query)
    if not size or len(blob) not in (size*4,size*8,size*12):
        return None
    values=memoryview(blob).cast('f')
    if len(values)==size:
        return DOT(values,query)
    return max(DOT(values[i:i+size],query) for i in range(0,len(values),size))


def dense(db,where,params,encoder,query):
    """Two stages, normalized coarse vectors followed by full precision rescoring."""
    name=encoder.name
    items=' FROM vectors v JOIN chunks c ON v.idx=c.idx JOIN sources s ON s.id=c.source WHERE v.encoder=? AND '+where
    if not name or not db.execute('SELECT 1'+items+' LIMIT 1',[name,*params]).fetchone():return {}
    q=encoder.query(query)
    head=prefix(q)
    def candidates():
        for row in db.execute('SELECT c.idx,v.head'+items,[name,*params]):
            score=_similarity(row[1],head)
            if score is not None:
                yield score,row[0]
    top=[v for _,v in heapq.nlargest(192,candidates())]
    if not top:return {}
    rows=db.execute('SELECT idx,full FROM vectors WHERE encoder=? AND idx IN ('+','.join('?'*len(top))+')',[name,*top])
    values=[(row[0],score) for row in rows if (score:=_similarity(row[1],q)) is not None]
    return dict(sorted(values,key=lambda x:-x[1])[:80])


def _add(scores,ids,weight):
    for i,k in enumerate(ids):
        scores[k]+=weight*20/(20+i)


def _even(rows,n):
    if len(rows)<=n:return rows
    if n==1:return [rows[0]]
    return [rows[round(i*(len(rows)-1)/(n-1))] for i in range(n)]


def _coverage(db,where,params,limit):
    # The window is over real sections. A 100-page chapter should not
    # crowd out a one-page epilogue or a second book in a collection.
    chapters=list(db.execute('SELECT min(c.idx) AS first,max(c.idx) AS last,c.source FROM chunks c '
              'JOIN sources s ON c.source=s.id WHERE '+where+' GROUP BY c.source,c.section ORDER BY s.rowid,c.section',params))
    if not chapters:return []
    groups=defaultdict(list)
    for row in chapters:groups[row[2]].append(row)
    groups=_even(list(groups.values()),limit)
    selected=[]
    for i,group in enumerate(groups):
        budget=(limit-len(selected))//(len(groups)-i)
        for start,stop,_ in _even(group,max(1,budget)):
            samples=max(1,budget//len(group))
            selected.extend(_even(range(start,stop+1),samples))
    return selected


def _rows(db,ids,where,params,columns):
    if not ids:return {}
    return {r['idx']:dict(r) for r in db.execute('SELECT '+columns+' FROM chunks c JOIN sources s ON s.id=c.source '
        'WHERE '+where+' AND c.idx IN ('+','.join('?'*len(ids))+')',[*params,*ids])}


def _connect(db,store,rows,seeds,words,where,params,columns):
    """Expand on rare shared motifs; propagate relevance through a bounded passage graph."""
    vocab=Counter()
    for k in seeds[:4]:
        row=rows.get(k)
        if row:
            counts=Counter(w for w in terms(row['body']) if len(w)>1 and w not in words and not w.isdigit())
            vocab.update(dict(counts.most_common(90)))
    if not vocab:return {}
    # Global frequency is a stop-word prior. Every candidate lookup is scoped.
    if store.fts:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.vocab USING fts5vocab(main,lex,'row')")
        freq=dict(db.execute('SELECT term,doc FROM temp.vocab WHERE term IN ('+','.join('?'*len(vocab))+')',list(vocab)))
    else:
        freq=dict(db.execute('SELECT t,count(*) FROM terms WHERE t IN ('+','.join('?'*len(vocab))+') GROUP BY t',list(vocab)))
    motifs=[w for w in vocab if 1<freq.get(w,0)<1000]
    motifs.sort(key=lambda w:-(1+math.log(vocab[w]))/(1+math.log(freq[w])))
    if not motifs:return {}
    extra=lexical(db,store.fts,where,params,motifs[:16],32)
    rows.update(_rows(db,[k for k in extra if k not in rows],where,params,columns))
    # Each walk alternates passage → shared term → passage with restart at the query.
    ids=[k for k in dict.fromkeys([*seeds[:10],*extra]) if k in rows]
    members=defaultdict(list)
    for k in ids:
        for key in set(terms(rows[k]['body'])) & set(motifs[:40]):
            members[key].append(k)
    weights=defaultdict(Counter)
    for key,nodes in members.items():
        if not 2<=len(nodes)<=10:continue
        for a in nodes:
            for b in nodes:
                if a!=b:
                    weights[a][b]+=1/(math.log2(1+freq[key])*len(nodes))
    seed={k:1/(1+pos) for pos,k in enumerate(seeds[:4]) if k in rows}
    total=sum(seed.values()) or 1
    seed={k:v/total for k,v in seed.items()}
    prev=seed
    for _ in range(5):
        scores=Counter()
        for k,v in prev.items():
            if weights[k]:
                scale=.68*v/sum(weights[k].values())
                for dest,w in weights[k].items():scores[dest]+=w*scale
        prev={k:scores[k]+.32*seed.get(k,0) for k in ids}
    return {k:v for k,v in sorted(prev.items(),key=lambda x:-x[1]) if v>.002 and k not in seed}


def _text(row):
    return '\n'.join((row['title'][:100],row['heading'][:100],embedding_body(row['body'])))


def _weights(query,words,rows):
    counts=Counter()
    for row in rows.values():
        counts.update(set(terms(row['body']))&words)
    return {w:.8+math.log((len(rows)+1)/(1+counts[w])) for w in words if counts[w]>0}


def _mmr(rows,scored,query_words,limit,mode):
    chosen=[]
    chosen_terms=[]
    seen=set()
    selected=Counter()
    sections=Counter()
    best=max((x[0] for x in scored),default=1) or 1
    choices=[]
    for score,k in scored:
        row=rows[k]
        words=set(terms(row['body']))
        choices.append((score/best,k,words,words & query_words))
    while choices and len(chosen)<limit:
        winner=None
        gain=-1e9
        for i,(score,k,words,covered) in enumerate(choices):
            row=rows[k]
            repeat=max((len(words & other)/max(1,len(words | other)) for other in chosen_terms),default=0)
            if repeat>.94:continue
            section=(row['source'],row['section'])
            diversity=.29 if mode in ('overview','style','timeline','connections') else .11
            new=len(covered-seen)/max(1,len(query_words))
            value=(score+.20*new-.38*repeat-diversity*min(2,sections[section])
                   -.08*min(3,selected[row['source']]))
            if value>gain:
                gain=value
                winner=i
        if winner is None:break
        _,k,words,covered=choices.pop(winner)
        chosen.append(k)
        seen.update(covered)
        chosen_terms.append(words)
        selected[rows[k]['source']]+=1
        sections[(rows[k]['source'],rows[k]['section'])]+=1
    return chosen


def style_profile(rows):
    """Descriptive evidence for writing assistance, not an attribution model."""
    lengths=[]
    chars=quotes=questions=exclamations=paragraphs=0
    for row in rows:
        body=row['body']
        for paragraph in body.splitlines():
            text=re.sub(r'\s+','',paragraph)
            if not text:continue
            paragraphs+=1
            chars+=len(text)
            for pair in re.finditer(r'“([^”\n]+)”|「([^」\n]+)」|『([^』\n]+)』|"([^"\n]+)"',text):
                quotes+=len(pair[0])-2
            questions+=len(re.findall(r'[？?]+',text))
            exclamations+=len(re.findall(r'[！!]+',text))
            for sentence in re.split(r'[。！？!?…]+[”」』"]*|(?<!\d)\.+(?=\s|$)',paragraph):
                n=len(re.sub(r'\s+','',sentence))
                if n:lengths.append(n)
    lengths.sort()
    return {'sampledPassages':len(rows),'sampledSources':len({r['source'] for r in rows}),
            'charactersExcludingSpaces':chars,'paragraphsInSample':paragraphs,
            'medianSentenceChars':median(lengths) if lengths else 0,
            'p90SentenceChars':lengths[math.ceil(len(lengths)*.90)-1] if lengths else 0,
            'quotedCharShare':round(quotes/max(1,chars),4),
            'questionsPer1000Chars':round(questions*1000/max(1,chars),2),
            'exclamationsPer1000Chars':round(exclamations*1000/max(1,chars),2)}


def retrieve(store,db,book,sources,query,*,columns,quote,limit=8,mode='auto',
             start=None,end=None,questions=None,neural=True,cancel=None):
    if not isinstance(query,str) or len(query)>4096:
        raise ValueError('检索问题过长')
    query=query.strip()
    if mode=='auto':mode=mode_for(query)
    if mode not in MODES or not query and mode not in ('overview','style','timeline'):
        raise ValueError('请输入检索问题')
    if type(limit)!=int or not 1<=limit<=40:raise ValueError('结果数须为 1–40')
    if questions is not None and (not isinstance(questions,list) or len(questions)>5 or
            any(not isinstance(q,str) or not 0<len(q)<=500 for q in questions)):
        raise ValueError('最多同时查找五个子问题')
    where,args=_where(book,sources,start,end)
    words=query_terms(query)
    queries=[query,*list(dict.fromkeys(questions or []))]
    match=normal(query.strip('‘’“”「」"'))
    phrases=[normal(p) for p in QUOTED.findall(query)]
    scores=Counter()
    methods=[]
    anchors,roles=_relationship(query) if mode=='connections' else ((),())
    primary=lexical(db,store.fts,where,args,words)
    _add(scores,primary,1)
    if primary:methods.append('bm25' if store.fts else 'terms')
    for q in queries[1:]:
        keys=query_terms(q)
        words.extend(k for k in keys if k not in words)
        _add(scores,lexical(db,store.fts,where,args,keys,24),.8)
    # "时间线" itself shares a bigram with any sentence mentioning 时间.
    # A navigation request spans sections unless it names an actual subject.
    subject=TIME.sub('',query)
    subject=re.sub(r'(?i)(?:帮我|请|把|给我|按|全书|这本书|故事|剧情|事件|一条|列出|梳理|整理|总结|生成|概括|做个|的|做|画出)|\b(?:give|me|a|the|make|show|build|create|plot|of|events|in|this|novel|book)\b','',subject)
    overview=mode in ('style','overview') or mode=='timeline' and (
        not query_terms(subject) or GLOBAL.search(query) or not primary and len(words)<=10)
    nav=[]
    if overview:
        nav=_coverage(db,where,args,min(limit*2,60))
        for k in nav:scores[k]+=1.1
        methods.append('sections')
    if mode=='quote' or phrases or 1<=len(match)<=120:
        # FTS terms alone cannot guarantee a literal quote. Scan the explicitly
        # scoped body for quoted, short or punctuation-sensitive lookups.
        needles=[match] if mode=='quote' or not phrases else phrases[:4]
        if needles and needles[0]:
            for literal in needles:
                if mode!='quote' and len(literal)>48:continue
                if mode!='quote' and not phrases and len(literal)>10 and len(primary)>0:continue
                rows=db.execute('SELECT c.idx FROM chunks c JOIN sources s ON s.id=c.source WHERE '
                                +where+' AND instr(lower(c.body),?)>0 ORDER BY c.idx LIMIT 128',[*args,literal])
                for r in rows:scores[r[0]]+=1
    degraded=False
    similarities={}
    encoder=store.encoder
    if neural and query and mode!='quote' and encoder.name:
        try:
            similarities=dense(db,where,args,encoder,query)
            if similarities:
                _add(scores,similarities,1.15)
                methods.append('dense')
        except (ValueError,OSError,KeyError,TimeoutError):
            degraded=True
    if cancel and cancel():raise InterruptedError('已取消')
    rows=_rows(db,list(scores),where,args,columns)
    related={}
    relations=set()
    if roles:
        candidates=lexical(db,store.fts,where,args,list(roles),96)
        extra=_rows(db,[k for k in candidates if k not in rows],where,args,columns)
        for k,row in (*rows.items(),*extra.items()):
            text=normal(row['body']).translate(HAN_FOLD)
            if any(anchor in text for anchor in anchors) and any(role in text for role in roles):
                relations.add(k)
                rows[k]=row
                scores[k]+=1
        if relations:methods.append('roles')
    if mode=='connections' and rows:
        # A flat dense shortlist often contains partial answers. Only the
        # strongest pivots should seed the walk, never all those answers.
        pivots=(primary or [k for k,v in similarities.items() if v>(.88 if (encoder.name or '').startswith('multilingual-e5') else .4)])[:2]
        related=_connect(db,store,rows,pivots,set(words),where,args,columns)
        if related:
            _add(scores,related,.75)
            methods.append('links')
    weights=_weights(query,set(words),rows)
    # A single coincidental hit is not full coverage when every other
    # query term is absent. Keep the missing-term penalty bounded for prose.
    total=sum(weights.values())+.5*min(8,len(set(words)-weights.keys())) or 1
    features={}
    for k,row in rows.items():
        body=normal(row['body'])
        exact=bool(match and match in body)
        if mode=='quote' and not exact:continue
        coverage=sum(weights.get(w,0) for w in set(terms(body)))/total
        phrase=sum(1 for p in phrases if p in body)
        lex=coverage+min(1,phrase*.7)+int(exact)*1.2
        # Strong evidence for a rare spelling must survive a weak reranker.
        score=scores[k]*.37+lex+max(0,similarities.get(k,0))*.48+min(.4,related.get(k,0)*3)
        if k in nav:score+=.25
        if k in relations:score+=.75
        features[k]=(score,coverage,phrase,exact)
    ranked=sorted(features,key=lambda k:(-features[k][0],k))
    relevance={}
    if neural and query and mode!='quote' and ranked and encoder.name and not degraded:
        try:
            top=ranked[:12]
            values=encoder.rerank(query,[_text(rows[k]) for k in top])
            if values is not None:
                if len(values)!=len(top):raise ValueError('重排结果不完整')
                relevance=dict(zip(top,values))
                methods.append('rerank')
        except (ValueError,OSError,KeyError,TimeoutError):
            degraded=True
    # E5 has a high, compressed cosine baseline. Estimate separation
    # against nearby alternatives rather than applying a Qwen threshold.
    cosine_floor=.57
    if (encoder.name or '').startswith('multilingual-e5') and similarities:
        values=list(similarities.values())
        if len(values)<4:
            cosine_floor=max(.855,max(values)-.018)
        else:
            center=median(values)
            mad=median(abs(v-center) for v in values)
            # Low absolute baselines can be cross-language matches. Only
            # accept them when they stand out from the rest of the corpus.
            margin=.011 if max(values)>=.845 else .028
            cosine_floor=max(center+max(margin,1.6*mad),max(values)-.026)
    keep=[]
    for k in ranked:
        score,coverage,phrase,exact=features[k]
        confidence=relevance.get(k,0)
        if not (overview or exact or phrase or coverage>0 or k in related or k in relations or confidence>.05 or
                similarities.get(k,0)>=cosine_floor or k in primary):
            continue
        if not overview and not phrase and not exact and k not in related and k in relevance and (
                confidence<.02 and coverage<.1 and similarities.get(k,0)<.5):
            continue
        keep.append((score+confidence*1.4,k))
    keep.sort(key=lambda p:(-p[0],p[1]))
    chosen=_mmr(rows,keep[:max(48,limit*3)],set(words),limit,mode)
    if mode=='timeline':
        chosen.sort(key=lambda k:(rows[k]['ordinal'],rows[k]['seq']))
    if cancel and cancel():raise InterruptedError('已取消')
    result=[]
    for k in chosen:
        entry=quote(rows[k])
        if k in related:entry['related']=True
        result.append(entry)
    reply={'items':result,'mode':mode,'methods':methods,'degraded':degraded}
    if mode=='style' and result:
        ids=_coverage(db,where,args,160)
        sample=_rows(db,ids,where,args,columns)
        reply['style']=style_profile([sample[k] for k in ids if k in sample])
        methods.append('style')
    return reply
