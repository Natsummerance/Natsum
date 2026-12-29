"""Hybrid retrieval with structural navigation. Results always resolve to original text."""
from __future__ import annotations

from collections import Counter, defaultdict
import heapq
import json
import math
import operator
from pathlib import Path
from statistics import median
import re
import unicodedata
from urllib.parse import urlsplit

from .neural import QWEN, embedding_body, prefix

_CJK = r'\u3400-\u9fff\uf900-\ufaff\U00020000-\U0002ffff\U00030000-\U0003347f\u3040-\u30ff\uac00-\ud7af'
# Unicode 17.0, supplementary CJK blocks G, H and J include targets of kSimplifiedVariant.
# https://www.unicode.org/Public/17.0.0/ucd/Blocks.txt
# Python's \w includes Han. A date, Latin code or product name before a
# Chinese sentence must not turn the entire sentence into one 90-char token.
WORDS = re.compile(rf'[{_CJK}]+|[^\W_{_CJK}]+')
CJK = re.compile(rf'[{_CJK}]')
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
TIME = re.compile(r'时间线|按(?:时间|章节|先后)顺序|timeline|chronolog(?:y|ical(?:ly)?|ies)',re.I)
STYLE = re.compile(r'写法|文风|风格|修辞|笔法|句式|文笔|叙事节奏|写作手法|\b(?:style|diction|prose)\b',re.I)
DOT = getattr(math,'sumprod',lambda a,b:sum(map(operator.mul,a,b)))
MODES=('answer','quote','overview','timeline','style','connections')

# In a writing request distinguish its topic from instructions to the author.
# The full prompt still goes to the model. Only retrieval uses the short form.
_COMPOSE = re.compile(
    r'(?:续写|扩写|改写|撰写|起草|编写|创作|构思|拟写|写成|写出|帮我写|请写|描写)(?!风格|手法|技巧|过程|背景|时间|者)'
    r'|写(?=一|个|篇|段|部|首|则|[0-9]|短[篇文]|故事|小说)'
    r'|^写(?!作|法|的|了)|\b(?:write|rewrite|draft|compose|craft)\b')
_ASSIGNMENT = re.compile(
    r'(?<![第\d一二两三四五六七八九十百千])(?:不超过|不少于|约|至少)?[\d一二两三四五六七八九十百千]{1,8}'
    r'(?:[~-]\d{1,8})?\s*(?:个?字(?:左右)?|(?:个|条|份|处|家)?(?:不同|独立)?(?:来源|出处|事实依据)|篇|段|章|则|幕|首|封)'
    r'|(?:请用|请以|参考|基于|根据|结合|使用|选中|已选|所选|知识库|语料库|资料库|背景资料|资料|关于|围绕|帮我|给我)'
    r'|(?:引用|注明|标注|附上|给出|列出|来源|出处|链接|原文|证据|风格|文风|短篇|短文|小说|故事|第[一三]人称)'
    r'|\b(?:\d{1,8}[- ]?words?|based|using|selected|collection|corpus|knowledge\s+base|materials?|short|story|'
    r'novel|fiction|vignette|paragraph|narrative|cite|citations?|sources?|references?|include|use|independent|different)\b')
_CREDIT = re.compile(
    r'(?:文末|文后|末尾|尾注|另附|最后|at the end|include|provide|cite)\s*'
    r'[^。！？!?;\n]{0,100}(?:引用|出处|链接|来源|参考文献|citations?|references?|sources?)')
_DIRECTIVE = frozenset(('请 我 的 里 中 用 从 以 并 按 加 个 字 为 把 和 及 与 了 要 写 只 仅 并附 文后 分别 不同 两个 '
                        '至少 以上 本机 本次会话 不要联网 不联网 无需联网 two three each them').split())


def _writing_focus(query):
    """None for a search, '' for a whole-collection writing task, else subject words."""
    text=normal(query).translate(HAN_FOLD)
    if not _COMPOSE.search(QUOTED.sub(' ',text)):return None
    parts=[]
    for i,part in enumerate(QUOTED.split(text)):
        if i%2:
            # A quoted title or phrase may itself contain an instruction word.
            parts.append('“'+part+'”')
            continue
        # A separate credit instruction must not retrieve page footers instead
        # of the subject. Keep any sentence that also describes the writing task.
        sentences=re.split(r'[。！？!?；;\n]+|(?<=\.)\s+',part)
        part=' '.join(s for s in sentences if _COMPOSE.search(s) or not _CREDIT.match(s.strip()))
        part=_ASSIGNMENT.sub(' ',_COMPOSE.sub(' ',part))
        parts.extend(w for w in WORDS.findall(part) if w not in STOP and w not in _DIRECTIVE)
    return ' '.join(parts)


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
    score=DOT(values,query) if len(values)==size else max(
        DOT(values[i:i+size],query) for i in range(0,len(values),size))
    return score if math.isfinite(score) else None


def dense(db,where,params,encoder,query,background=None):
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
    control=None
    if background is not None and len(top)>=4 and name.startswith('multilingual-e5'):
        reference=getattr(encoder,'query_reference',None)
        if callable(reference):control=reference(query)
    values=[]
    for idx,blob in rows:
        score=_similarity(blob,q)
        if score is None:continue
        values.append((idx,score))
        if control is not None and len(q)==len(control):
            # Compare like with like, including the window within a long passage.
            data=memoryview(blob).cast('f')
            view=max((data[i:i+len(q)] for i in range(0,len(data),len(q))),key=lambda part:DOT(part,q))
            background[idx]=DOT(view,control)
    return dict(sorted(values,key=lambda x:(-x[1],x[0]))[:80])


def _unanchored(similarities,background,floor):
    """Reorder only pure E5 search. Never promote a secondary hit to direct evidence."""
    if len(similarities)<4 or not similarities.keys()<=background.keys():return {},set(),set()
    # Some passages match short, generic questions regardless of topic.
    # A contrast score supplements the raw cosine, without changing its scale
    # for direct acceptance. Generic hits cannot seed the graph.
    lift={k:v-background[k] for k,v in similarities.items()}
    adjusted={k:v+lift[k] for k,v in similarities.items()}
    generic={k for k,v in similarities.items() if v<.845 and lift[k]<.018}
    center=median(similarities.values())
    if max(similarities.values())-center<.011:return adjusted,generic,set()
    candidates=sorted((k for k in adjusted if k not in generic),key=lambda k:-adjusted[k])
    # Cross-language query baselines can move together. A generic-looking
    # document remains a lead only if it beats every neighbour in both views
    # by a full E5 margin and beats its own generic reference. It still cannot
    # seed the evidence graph or become a direct result.
    winner=max(similarities,key=similarities.get)
    consensus=set()
    if winner in generic and similarities[winner]>=floor and lift[winner]>0 and all(
            view[winner]-max(v for k,v in view.items() if k!=winner)>=.026
            for view in (similarities,adjusted)):
        consensus.add(winner)
    if not candidates:return adjusted,generic,consensus
    # Provide at most two *leads* within one normal E5 separation margin.
    # They must independently stand out after removing background affinity.
    middle=median(adjusted.values())
    spread=median(abs(v-middle) for v in adjusted.values())
    minimum=max(adjusted[candidates[0]]-2*.026,middle+max(.011,spread))
    leads=[k for k in candidates if floor-.028<=similarities[k]<floor and
           adjusted[k]>=minimum and lift[k]>=.026]
    # A low-contrast affinity should not be treated as corroboration just
    # because the rest of the library is a poor match. Retain the passage
    # for inspection, without allowing a chain of links to strengthen it.
    direct=[k for k in candidates if similarities[k]>=floor]
    weak=[k for k in direct if lift[k]<.026 or adjusted[k]-middle<max(.026,2*spread)]
    generic.update(weak)
    optional=sorted(set(weak+leads).union(consensus),key=lambda k:(-adjusted[k],k))
    return adjusted,generic,set(optional[:2])


def _reciprocal_lead(encoder,query,rows,scores,background,floor):
    """Require mutual, locally distinctive affinity when the first pass abstained."""
    reverse=getattr(encoder,'reverse_affinity',None)
    if not callable(reverse):return None
    lift={k:v-background[k] for k,v in scores.items() if k in rows}
    keys=sorted(lift,key=lambda k:(-lift[k],k))[:8]
    if len(keys)<4:return None
    best=keys[0]
    def distinctive(values):
        mid=median(values)
        return (values[0]>max(values[1:]) and
                values[0]-mid>max(.011,median(abs(v-mid) for v in values)))
    if scores[best]<floor-2*.026 or lift[best]<-.011 or not distinctive([lift[k] for k in keys]):
        return None
    inverse=reverse(query,[rows[k]['body'] for k in keys])
    if (inverse and len(inverse)==len(keys) and all(map(math.isfinite,inverse))
            and inverse[0]>0 and distinctive(inverse)):
        return best
    return None


def _cosine_floor(encoder,similarities):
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
    return cosine_floor


def chapter_subject(query,mode,writing,questions):
    """A polite chapter locator adds no document terms to a single named event.

    This only changes lexical candidate generation. Quotes, quoted titles,
    multiple subquestions, prose requests and the embedding prompt stay intact.
    """
    if mode!='answer' or writing or questions or QUOTED.search(query):return query
    named=re.fullmatch(r'(?:[请請][问問]\s*)?([㐀-鿿]{4,32}?)(?:是)?(?:在|出自|[见見][于於]|[发發]生在)?'
                       r'第?(?:哪一?|几|幾)(?:章[节節]?|[节節回段])(?:里|裡|中)?[？?。]?',query)
    return named[1] if named else query


def _fusion_scores(engine,similarities,hybrid):
    """Center the E5 cosine supplement only where it competes with lexical evidence.

    E5's high common baseline otherwise contributes almost the same lexical
    bonus to every vector finalist, even the near-median ones. Preserve the
    raw ranking and absolute confidence tests independently of this term.
    """
    if not (hybrid and (engine or '').startswith('multilingual-e5') and len(similarities)>=4):
        return similarities
    base=median(similarities.values())
    return {k:min(1.,max(0.,value-base)/max(1e-6,1.-base)) for k,value in similarities.items()}


def _add(scores,ids,weight):
    for i,k in enumerate(ids):
        scores[k]+=weight*20/(20+i)


def _primary(scores,db,fts,where,params,keys,spread):
    """Recover sources crowded out *before* fusion by a long repetitive text."""
    batch=lexical(db,fts,where,params,keys)
    _add(scores,batch,1)
    if not spread or len(batch)<96:return batch
    ids=batch[:]
    excluded=[]
    # At most two bounded follow-ups. Never relax the original source or chapter scope.
    for _ in range(2):
        dominating=db.execute('SELECT source FROM chunks WHERE idx IN ('+','.join('?'*len(batch))+') '
                              'GROUP BY source HAVING count(*)>=?', [*batch,len(batch)//4])
        sources=[r[0] for r in dominating]
        if not sources:break
        excluded.extend(sources)
        clause=where+' AND c.source NOT IN ('+','.join('?'*len(excluded))+')'
        batch=lexical(db,fts,clause,[*params,*excluded],keys,48)
        new=[idx for idx in batch if idx not in scores]
        _add(scores,new,.75)
        ids.extend(new)
        if len(batch)<48:break
    return ids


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


def _pending(db,where,params,name):
    """Prefer sources without a single vector. Return only small sampling bounds."""
    return list(db.execute(
        'SELECT c.source,min(c.seq),max(c.seq),count(*) AS n FROM chunks c '
        'JOIN sources s ON s.id=c.source WHERE '+where+
        ' AND NOT EXISTS(SELECT 1 FROM vectors v WHERE v.encoder=? AND v.idx=c.idx) '
        'GROUP BY c.source ORDER BY n=s.segments DESC,s.rowid LIMIT 12',[*params,name]))


def _sample_pending(db,groups,where,params,name,represented,budget):
    # Allocate one slot per source before spending the remainder on longer
    # sources. Avoid always sampling the footer of a freshly imported page.
    groups=sorted(groups,key=lambda group:group[0] in represented)
    counts=Counter()
    for _ in range(budget):
        available=[g for g in groups if counts[g[0]]<g[3]]
        if not available:break
        source=min(available,key=lambda g:counts[g[0]])[0]
        counts[source]+=1
    selected=[]
    for source,first,last,_ in groups:
        for i in range(counts[source]):
            pos=first+i*(last-first+1)//counts[source]
            row=db.execute('SELECT c.idx FROM chunks c JOIN sources s ON c.source=s.id WHERE '+where+
                ' AND c.source=? AND c.seq>=? AND NOT EXISTS(SELECT 1 FROM vectors v '
                'WHERE v.encoder=? AND v.idx=c.idx) ORDER BY c.seq LIMIT 1',[*params,source,pos,name]).fetchone()
            if row and row[0] not in selected:selected.append(row[0])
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


def _heading_scores(rows,query,words):
    """Title evidence localizes the parent section, never an exact quotation.

    FTS repeats a heading in every child. Give each occurrence a bounded
    parent score and let the body, reranker and diversity choose the child.
    Distinguish a partial subject match from an exact, distinctive title.
    """
    if not query or not words:return {}
    terms_by_heading={}
    subject=normal(query).translate(HEADING_FOLD).strip('“”‘’「」『』《》"')
    result={}
    for k,row in rows.items():
        name=row['heading']
        if not name:continue
        if name not in terms_by_heading:
            folded=normal(name).translate(HEADING_FOLD)
            shared=set(terms(name))&words
            # A one-token mention in a long prompt is usually incidental.
            ratio=len(shared)/len(words)
            value=0.
            if len(subject)>=3 and subject in folded:value=1.28
            elif len(shared)>=2:value=.78*min(1.,ratio*1.45)
            elif shared and len(words)<=3:value=.24
            terms_by_heading[name]=value
        if terms_by_heading[name]:result[k]=terms_by_heading[name]
    return result


def _single_fragment(words,tokens,heading,phrases,questions,writing):
    """A lone bigram in an otherwise unmatched CJK question is a lead only.

    Do not suppress explicit quotes, independent subquestions, short terms,
    creative briefs or an independently supported semantic match.
    """
    if len(words)<4 or phrases or questions or writing or heading:return False
    if not all(CJK.match(w) and len(w)<=2 for w in words):return False
    # Several unrelated pages each matching a different two-character
    # fragment are not collectively a match for a long compound either.
    found=False
    for bag in tokens.values():
        overlap=words&bag
        if len(overlap)>1:return False
        found=found or bool(overlap)
    return found


def _weights(words,tokens):
    counts=Counter()
    for bag in tokens.values():
        counts.update(bag&words)
    return {w:.8+math.log((len(tokens)+1)/(1+counts[w])) for w in words if counts[w]>0}


REGISTRY_NAMES={'ac','asn','co','com','edu','gov','go','mil','net','org','or','ne'}


# Verified first-party aliases. Keep fetch permissions, citation targets and
# duplicate keys host-specific. A similar-looking label alone proves nothing.
# https://www.chinanews.com.cn/gn/2023/03-21/9975606.shtml
# https://www.news.cn/linktous.htm
_PUBLISHER_ALIASES={'chinanews.com':'chinanews.com.cn','xinhuanet.com':'news.cn'}


def source_site(url):
    """Conservative grouping for diversity only. Never used to authorize a URL."""
    labels=(urlsplit(url).hostname or '').rstrip('.').split('.')
    base=3 if len(labels)>=3 and len(labels[-1])==2 and labels[-2] in REGISTRY_NAMES else 2
    # Count language editions, blogs, archives and newspaper sections of a
    # publisher together. Grouping is deliberately conservative for multi-
    # tenant platforms. Exact host names and full links stay on every result.
    domain='.'.join(labels[-base:])
    return _PUBLISHER_ALIASES.get(domain,domain)


def _site(row):
    origin=row.get('origin','')
    if origin.startswith(('http://','https://')):
        try:
            if domain:=source_site(origin):return domain
        except ValueError:pass
    return row['source']


def _shortlist(rows,ranked,budget):
    """Keep high ranks and reserve some candidates from unrepresented sites and sources."""
    if len(ranked)<=budget:return ranked
    chosen=set(ranked[:budget-budget//3])
    for group in (_site,operator.itemgetter('source')):
        seen={group(rows[k]) for k in chosen}
        for k in ranked:
            if len(chosen)>=budget:break
            key=group(rows[k])
            if key not in seen:
                chosen.add(k)
                seen.add(key)
    for k in ranked:
        if len(chosen)>=budget:break
        chosen.add(k)
    return [k for k in ranked if k in chosen]


def _mmr(rows,scored,tokens,query_words,limit,mode,writing=False,aspects=(),corroborated=()):
    from .identity import passage_key
    chosen=[]
    seen=set()
    selected,sections,sites=Counter(),Counter(),Counter()
    repeat=Counter()
    unique=set()
    choices=[]
    for score,k in scored:
        # The same bag of words can describe two opposite events. Only discard
        # repeated text. Keep word overlap as a soft diversity penalty below.
        text=passage_key(rows[k]['body'])
        if text in unique:continue
        unique.add(text)
        choices.append(k)
    choices=_shortlist(rows,choices,max(48,limit*3))
    scores={k:v for v,k in scored}
    best=max(scores.values(),default=1) or 1
    domains={k:_site(rows[k]) for k in choices}
    coverage={k:tokens[k]&query_words for k in choices}
    unanswered=set(range(len(aspects)))
    missing_scene=bool(corroborated)
    answers={k:{i for i,keys in enumerate(aspects) if keys<=coverage[k]} for k in choices}
    diversity=.29 if mode in ('overview','style','timeline','connections') else .11
    while choices and len(chosen)<limit:
        winner=None
        gain=-1e9
        for i,k in enumerate(choices):
            row=rows[k]
            section=(row['source'],row['section'])
            new=len(coverage[k]-seen)/max(1,len(query_words))
            value=(scores[k]/best+.20*new-.38*repeat[k]-diversity*min(2,sections[section])
                   -.08*min(3,selected[row['source']])-(.16 if writing else .06)*min(2,sites[domains[k]]))
            if chosen and unanswered&answers[k]:value+=.35
            # A corroborated indirect scene is a distinct angle. Retain the
            # highest-confidence direct result, and reward that angle once
            # using the same weight as covering a new query concept.
            if chosen and missing_scene and k in corroborated:value+=.20
            if value>gain:
                gain=value
                winner=i
        if winner is None:break
        k=choices.pop(winner)
        chosen.append(k)
        seen.update(coverage[k])
        if k in corroborated:missing_scene=False
        unanswered-=answers[k]
        selected[rows[k]['source']]+=1
        sites[domains[k]]+=1
        sections[(rows[k]['source'],rows[k]['section'])]+=1
        if len(chosen)==limit:break
        # Incremental maximum similarity, one comparison per pair.
        for j in choices:
            shared=len(tokens[j]&tokens[k])
            overlap=shared/max(1,len(tokens[j])+len(tokens[k])-shared)
            repeat[j]=max(repeat[j],overlap)
    return chosen


def style_profile(rows):
    """Descriptive evidence for writing assistance, not an attribution model."""
    from .craft import quoted_spans
    lengths=[]
    chars=quotes=questions=exclamations=paragraphs=0
    for row in rows:
        body=row['body']
        for start,end in quoted_spans(body):
            quotes+=len(re.sub(r'\s+','',body[start+1:end-1]))
        for paragraph in body.splitlines():
            text=re.sub(r'\s+','',paragraph)
            if not text:continue
            paragraphs+=1
            chars+=len(text)
            questions+=len(re.findall(r'[？?]+',text))
            exclamations+=len(re.findall(r'[！!]+',text))
            for sentence in re.split(r'[。．！？!?…]+[”」』"]*|(?<!\d)\.+(?=\s|$)',paragraph):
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


def _missing_concept(text,quotes):
    """Mark incomplete literal support. Keep paraphrases for verification.

    A search for a short named event often recovers many references to just
    the subject. Check both ends, never assume a missing term is a missing fact.
    Restrict the signal to short keyword requests, not instructions or prose.
    """
    query=normal(text).translate(HAN_FOLD).strip(' .!?。，,！？')
    if not quotes or QUESTION.search(query):return []
    if 4<=len(query)<=16 and all(CJK.match(ch) and ch.isalpha() for ch in query):
        keys=[query[:2],query[-2:]]
    elif re.fullmatch(r'[a-zA-Z][a-zA-Z -]{3,64}',query):
        keys=query_terms(query)
        if not 2<=len(keys)<=5:return []
    else:return []
    seen=set()
    for q in quotes:
        seen.update(terms(q.get('heading','')))
        seen.update(terms(q['body']))
    return [word for word in dict.fromkeys(keys) if word not in seen and word not in STOP]


def _chapter_witnesses(rows,query,words,tokens):
    """Secondary reading positions for compact Han event descriptions.

    Only reason over the scoped lexical shortlist. Require a second witness
    before surfacing a title fragment or an isolated verb as an indirect lead.
    """
    text=normal(query).translate(HAN_FOLD).strip(' .!?。，,！？')
    if not 5<=len(text)<=32 or not all(CJK.match(c) for c in text):return {}
    if len(rows)<24 or len({r['source'] for r in rows.values()})!=1:return {}
    section={k:r['section'] for k,r in rows.items() if r['chapter'] and r['heading']}
    if len(set(section.values()))<4:return {}
    body={k:normal(rows[k]['body']).translate(HAN_FOLD) for k in section
          if text[:2] in tokens[k] and text[-2:] in tokens[k]}
    if any(text in passage for passage in body.values()):return {}
    titles={}
    shared={}
    frequency=Counter()
    for k,s in section.items():
        if s in titles:continue
        title=normal(rows[k]['heading']).translate(HEADING_FOLD)
        if text in title:return {}
        titles[s]=title
        shared[s]=words.intersection(terms(title))
        frequency.update(shared[s])
    hints={}
    picks={}
    for k,s in section.items():
        if len(shared[s])!=1:continue
        word=next(iter(shared[s]))
        if len(word)<2 or frequency[word]>3:continue
        other=(tokens[k]&words)-shared[s]
        if len(other)>=2 and any(set(t).isdisjoint(word) for t in other):
            # A distinct part of a long question can be in the section,
            # even if its name occurs only in a short title.
            picks[k]=(len(other),-frequency[word],0,-k)
        elif frequency[word]==1 and len(text)<=9 and word in (text[:2],text[-2:]):
            # A shortened name in the title needs support in the text too.
            witness=(set(text)&set(titles[s]))-set(word)
            if not witness:continue
            passage=normal(rows[k]['body']).translate(HAN_FOLD)
            if any(passage.count(c)>=2 for c in witness):
                picks[k]=(1,-1,sum(c in passage for c in set(word)),-k)
    if picks:hints[max(picks,key=picks.get)]='heading'
    # A verb between two names can survive as a single character when
    # neither of its adjacent query bigrams occurs in the original text.
    if 5<=len(text)<=9:
        choices=[]
        for split in range(max(2,len(text)-5),min(5,len(text)-2)):
            left,middle,right=text[:split],text[split],text[split+1:]
            if middle in left+right or left==right:continue
            hits=defaultdict(list)
            for k,b in body.items():
                if left in b and right in b and middle in b:hits[section[k]].append(k)
            for keys in hits.values():
                if len(keys)<2:continue
                best=max(keys,key=lambda k:body[k].count(middle))
                if not any(0<abs(rows[k]['seq']-rows[best]['seq'])<=2 for k in keys):continue
                count=body[best].count(middle)
                if count>=2:choices.append((count,len(keys),-best))
        if choices:hints[-max(choices)[2]]='local'
    return hints


def _scene_hints(db,where,args,columns,rows,query,tokens):
    """Find indirect leads only in an already saturated CJK lexical shortlist.

    A subject and an action may be named together in retrospective remarks,
    but the scene itself can describe that action in different words.
    No trained vocabulary. Never use two works to build the same association.
    """
    import itertools
    text=normal(query).translate(HAN_FOLD).strip(' .!?。，,！？')
    if not 4<=len(text)<=12 or not all(c.isalpha() and CJK.match(c) for c in text):return {}
    if len({r['source'] for r in rows.values()})!=1:return {}
    first,last=text[:2],text[-2:]
    # A surname or qualifier can be omitted in the action itself.
    if len(text)>=5 and sum(text[1:3] in t for t in tokens.values())>4*sum(first in t for t in tokens.values()):
        first=text[1:3]
    if first==last or first in STOP or last in STOP:return {}
    # Endpoints alone cannot stand for an additional independent concept.
    middle=text[text.index(first)+2:-2]
    inner=set(terms(middle)) if len(middle)>1 else set()
    if inner and any(inner&t for t in tokens.values()):return {}
    foreground=[k for k,t in tokens.items() if last in t]
    anchors=[k for k,t in tokens.items() if first in t]
    if not foreground or len(anchors)<2:return {}
    source=next(iter(rows.values()))['source']
    body={k:normal(rows[k]['body']).translate(HAN_FOLD) for k in set(foreground)|set(anchors)}
    if any(text in b for b in body.values()):return {}
    if any(first in title and last in title for title in
           (normal(row['heading']).translate(HAN_FOLD) for row in rows.values())):return {}
    hints={}
    # A concentrated subject in one of the candidate headings is a useful
    # lead when that same section also mentions the other concept's characters.
    headings={rows[k]['section'] for k in anchors if first in normal(rows[k]['heading']).translate(HAN_FOLD)}
    if len(headings)==1:
        options=[k for k in anchors if rows[k]['section'] in headings and body[k].count(first)>=2
                 and any(c in body[k] for c in last)]
        if options:
            sql=('SELECT DISTINCT c.section FROM lex JOIN chunks c ON c.idx=lex.rowid '
                 'JOIN sources s ON s.id=c.source WHERE lex MATCH ? AND c.source=? AND '+where+' LIMIT 2')
            if len(list(db.execute(sql,['heading : '+first,source,*args])))==1:
                return {max(options,key=lambda k:(body[k].count(first),-k)):'heading'}
    if not 2<=len(foreground)<=len(tokens)//3:return hints

    # Learn associations only from repeated occurrences in separate sections.
    freq=Counter()
    sections=defaultdict(set)
    for k in foreground:
        for w in terms(body[k]):
            if len(w)==2 and w.isalpha() and CJK.match(w) and w not in text:
                freq[w]+=1
                sections[w].add(rows[k]['section'])
    docs={w:sum(w in t for t in tokens.values()) for w in freq if len(sections[w])>=2}
    vocab=[w for w,n in freq.most_common() if w in docs and docs[w]<=len(tokens)/6]
    if not vocab:return hints
    extra={}
    def probe(expr,limit):
        sql=('SELECT c.idx FROM lex JOIN chunks c ON c.idx=lex.rowid JOIN sources s ON s.id=c.source '
             'WHERE lex MATCH ? AND c.source=? AND '+where+' ORDER BY rank,c.idx LIMIT ?')
        ids=[r[0] for r in db.execute(sql,['terms : ('+first+' AND ('+expr+'))',source,*args,limit])]
        extra.update(_rows(db,[k for k in ids if k not in rows and k not in extra],where,args,columns))
        for k in ids:
            if k not in body:body[k]=normal((rows.get(k) or extra[k])['body']).translate(HAN_FOLD)
        return ids

    def corroborated(ids,markers):
        groups=defaultdict(list)
        for k in ids:
            row=rows.get(k) or extra[k]
            passage=body[k]
            n=passage.count(first)
            if n<2 or not all(w in passage for w in markers):continue
            if len(markers)==1:
                w=markers[0]
                count=passage.count(w)
                if count<3:continue
                # A single, unrelated compound can contain the same character.
                if len({passage[m.start():m.start()+2] for m in re.finditer(w,passage)})<count*.55:continue
                score=min(n,count)
            else:
                a,b=markers
                # A chapter may contain unrelated subplots. Require a short
                # phrase-level link in each of the two supporting passages.
                if not re.search(f'(?:{a}[^。．！？.!?\\n]{{0,8}}{b}|{b}[^。．！？.!?\\n]{{0,8}}{a})',passage):continue
                score=math.log1p(n)*sum(math.log1p(passage.count(w)) for w in markers)
            groups[row['section']].append((score,k,row['seq']))
        for group in groups.values():
            for score,k,seq in group:
                near=[v for v,_,pos in group if 0<abs(pos-seq)<=2]
                if not near:continue
                if len(markers)==2:
                    # At least one passage must actually join the two phrases.
                    a,b=markers
                    if not any(a+b in body[j] or b+a in body[j] for _,j,pos in group if abs(pos-seq)<=2):continue
                yield score+max(near),k

    # A free character by itself is never enough. Require an independent
    # repeated lexical witness, a second passage and a strong subject.
    if not any(re.search(first+r'[^。．！？.!?\n]{0,16}'+last,body[k]) for k in foreground):
        burst=[]
        for char in dict.fromkeys(last):
            if char in first:continue
            for weight,k in corroborated(probe(char,10),(char,)):
                shared=sum(1/docs[w] for w in vocab[:80] if body[k].count(w)>=2)
                if shared:burst.append((shared,weight,k))
        if burst:hints[max(burst)[-1]]='local'
    # Two recurring phrases come from disjoint contexts of the action.
    # They must converge again beside the subject in two nearby passages.
    pivots=[w for w in vocab if len(sections[w])>=3 and freq[w]>=2*len(sections[w])][:16]
    pairs=[(a,b) for a,b in itertools.combinations(pivots,2) if not sections[a]&sections[b]]
    pairs=sorted(pairs,key=lambda pair:-min(freq[w] for w in pair))[:12]
    if pairs:
        ids=probe(' OR '.join('('+a+' AND '+b+')' for a,b in pairs),24)
        links=[item for pair in pairs for item in corroborated(ids,pair)]
        if links:hints[max(links)[1]]='contexts'
    for k in hints:
        if k not in rows:
            rows[k]=extra[k]
            tokens[k]=set(terms(body[k]))
    return hints


def retrieve(store,db,book,sources,query,*,columns,quote,limit=8,mode='auto',
             start=None,end=None,questions=None,neural=True,cancel=None):
    if not isinstance(query,str) or len(query)>4096:
        raise ValueError('检索问题过长')
    if questions is not None and (not isinstance(questions,list) or len(questions)>5 or
            any(not isinstance(q,str) or not q.strip() or len(q)>500 for q in questions)):
        raise ValueError('最多同时查找五个子问题')
    query=query.strip()
    focus=_writing_focus(query) if mode=='auto' and len(query)>2 else None
    writing=focus is not None
    if mode=='auto':
        if writing:
            query=focus or (questions[0].strip() if questions else '')
            mode='answer' if query else 'overview'
        else:mode=mode_for(query)
    if mode not in MODES or not query and mode not in ('overview','style','timeline'):
        raise ValueError('请输入检索问题')
    if type(limit)!=int or not 1<=limit<=40:raise ValueError('结果数须为 1–40')
    # "时间线" itself shares a bigram with any sentence mentioning 时间.
    # A navigation request spans sections unless it names an actual subject.
    subject=TIME.sub('',query)
    subject=re.sub(r'(?i)(?:帮我|请|把|给我|按|全书|这本书|故事|剧情|事件|一条|列出|梳理|整理|总结|生成|概括|做个|的|做|画出)|\b(?:give|me|a|the|make|show|build|create|plot|of|events|in|this|novel|book)\b','',subject)
    timeline=mode=='timeline' and (not query_terms(subject) or bool(GLOBAL.search(query)))
    if mode=='timeline' and not timeline:query=TIME.sub(' ',query).strip()
    where,args=_where(book,sources,start,end)
    # Strip a chapter locator only in the lexical path, preserving exact
    # quotes, subquestions, writing briefs and the original semantic query.
    prompt=query
    query=chapter_subject(query,mode,writing,questions)
    words=query_terms(query)
    queries=list(dict.fromkeys([query,*(q.strip() for q in questions or [])]))
    # A single neural request can include complementary and translated questions.
    semantic_query='\n'.join(q[:900//len(queries)-1] for q in queries) if len(queries)>1 else prompt
    match=normal(query.strip('‘’“”「」"'))
    phrases=[normal(p) for p in QUOTED.findall(query)]
    scores=Counter()
    methods=[]
    anchors,roles=_relationship(query) if mode=='connections' else ((),())
    primary=_primary(scores,db,store.fts,where,args,words,limit>1 and len(sources)!=1)
    aspects=[]
    for q in queries[1:]:
        keys=query_terms(q)
        if keys and len(keys)<=12:aspects.append(set(keys))
        words.extend(k for k in keys if k not in words)
        _add(scores,lexical(db,store.fts,where,args,keys,24),.8)
    if scores:methods.append('bm25' if store.fts else 'terms')
    overview=mode in ('style','overview') or timeline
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
    background={}
    pending=[]
    encoder=store.encoder
    engine=encoder.name if neural and query and mode!='quote' else None
    if engine:
        pending=_pending(db,where,args,engine)
        try:
            compare=not (primary or overview or questions or phrases or writing) and mode in ('answer','connections')
            similarities=dense(db,where,args,encoder,semantic_query,background if compare else None)
            if similarities:
                methods.append('dense')
        except (ValueError,OSError,KeyError,TimeoutError):
            degraded=True
    if cancel and cancel():raise InterruptedError('已取消')
    cosine_floor=_cosine_floor(encoder,similarities)
    adjusted,generic,leads=_unanchored(similarities,background,cosine_floor)
    if similarities:
        order=sorted(adjusted,key=lambda k:-adjusted[k]) if adjusted else similarities
        _add(scores,order,1.15)
        if adjusted:methods.append('contrast')
    rows=_rows(db,list(scores),where,args,columns)
    if adjusted and not leads and not any(v>=cosine_floor and k not in generic for k,v in similarities.items()):
        if cancel and cancel():raise InterruptedError('已取消')
        try:
            candidate=_reciprocal_lead(encoder,semantic_query,rows,similarities,background,cosine_floor)
            if candidate is not None:
                leads.add(candidate)
                methods.append('reciprocal')
        except (ValueError,OSError,KeyError,TimeoutError):
            degraded=True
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
        pivots=(primary or [k for k in similarities if similarities[k]>=cosine_floor and k not in generic])[:2]
        related=_connect(db,store,rows,pivots,set(words),where,args,columns)
        if adjusted:
            # Connections may supplement a translation, but shared generic
            # language alone should neither bury nor corroborate the seeds.
            related={k:v for k,v in related.items() if k not in generic and k not in leads}
        if related:
            _add(scores,related,.75)
            methods.append('links')
    tokens={k:set(terms(row['body'])) for k,row in rows.items()}
    hints={}
    if (store.fts and len(primary)>=24 and not overview and not writing
            and mode in ('answer','connections') and not questions and not phrases):
        # Keep this signal independent of the vector shortlist. Otherwise
        # paraphrases containing only the subject can suppress the actual scene.
        lexical_rows={k:rows[k] for k in primary if k in rows}
        lexical_tokens={k:tokens[k] for k in lexical_rows}
        hints=_chapter_witnesses(lexical_rows,query,set(words),lexical_tokens)
        if len(primary)>=96:
            hints.update(_scene_hints(db,where,args,columns,lexical_rows,query,lexical_tokens))
        for k in hints:
            rows[k]=lexical_rows[k]
            tokens[k]=lexical_tokens[k]
    vocab=set(words)
    headings=_heading_scores(rows,match,vocab) if mode!='quote' else {}
    if headings:methods.append('headings')
    fragment=not overview and _single_fragment(vocab,tokens,headings,phrases,questions,writing)
    weights=_weights(vocab,tokens)
    # A single coincidental hit is not full coverage when every other
    # query term is absent. Keep the missing-term penalty bounded for prose.
    total=sum(weights.values())+.5*min(8,len(set(words)-weights.keys())) or 1
    features={}
    supported=set()
    supplement=_fusion_scores(engine,adjusted or similarities,
                              bool(primary and not writing and mode in ('answer','connections')))
    for k,row in rows.items():
        body=normal(row['body'])
        exact=bool(match and match in body)
        if mode=='quote' and not exact:continue
        coverage=sum(weights.get(w,0) for w in tokens[k])/total
        phrase=sum(1 for p in phrases if p in body)
        if any(keys<=tokens[k] for keys in aspects):supported.add(k)
        lex=coverage+min(1,phrase*.7)+(1.2 if exact else .85 if k in supported else 0)
        # Strong evidence for a rare spelling must survive a weak reranker.
        score=scores[k]*.37+lex+max(0,supplement.get(k,0))*.48+min(.4,related.get(k,0)*3)
        score+=headings.get(k,0)
        if k in nav:score+=.25
        if k in relations:score+=.75
        if adjusted and k in related:score*=.35
        # One lexical-coverage unit per supported scene, never stack bonuses.
        if k in hints:
            if score>=1.:del hints[k]  # Keep strong, independent evidence direct.
            else:score=1.
        features[k]=(score,coverage,phrase,exact)
    if hints:methods.append('contexts')
    ranked=sorted(features,key=lambda k:(-features[k][0],k))
    relevance={}
    # The Qwen gateway returns the yes/no softmax, not a cosine. When
    # nothing matched lexically, a preference for "no" cannot establish
    # relevance. Keep independently supported borderline passages as leads.
    threshold=.5 if engine==QWEN and not primary and not overview else .05
    if engine and (ranked or pending) and not degraded and encoder.name==engine and callable(getattr(encoder,'rerank',None)):
        try:
            top=_shortlist(rows,ranked,12)
            # Keep the original finalists. Review the other channels in
            # spare positions in the same RPC, never above the 16-doc cap.
            top.extend(k for k in hints if k not in top and len(top)<16)
            # Before the background index catches up, a translated query may
            # have no lexical hits at all. Use spare space in the *same* RPC,
            # preserving all normal finalists. Never use a sample as evidence
            # until the local cross-encoder has actually judged it relevant.
            if pending and not overview and not engine.startswith('multilingual-e5'):
                ids=_sample_pending(db,pending,where,args,engine,{rows[k]['source'] for k in top},
                                    min(12,16-len(top)))
                more=_rows(db,[k for k in ids if k not in rows],where,args,columns)
                top=[*top,*more]
                rows.update(more)
            docs=[_text(rows[k]) for k in top]
            # Supplementary-plane characters can put 16 passages over the
            # gateway's 65535-byte wire limit. Trim only the extra samples.
            while len(top)>12 and len(json.dumps([semantic_query[:900],*docs],ensure_ascii=False).encode())>65400:
                docs.pop()
                top.pop()
            values=encoder.rerank(semantic_query,docs) if docs else None
            if values is not None:
                if len(values)!=len(top) or not all(map(math.isfinite,values)):
                    raise ValueError('重排结果不完整')
                relevance=dict(zip(top,values))
                for k in top:
                    if k not in features and relevance[k]>threshold:
                        ranked.append(k)
                        features[k]=(0,0,0,False)
                        tokens[k]=set(terms(rows[k]['body']))
                methods.append('rerank')
        except (TypeError,ValueError,OSError,KeyError,TimeoutError):
            degraded=True
    # A graph cannot establish relevance when every semantic seed was
    # rejected. Keep an unreviewed candidate only if it has direct support.
    if threshold==.5 and relevance:
        uncertain=[k for k in relevance if .05<relevance[k]<=threshold and
                   similarities.get(k,0)>=cosine_floor]
        leads.update(sorted(uncertain,key=lambda k:-relevance[k])[:2])
    if related and (fragment or relevance and not primary and not any(relevance.get(k,0)>threshold for k in pivots)):
        related={}
        methods.remove('links')
    keep=[]
    for k in ranked:
        score,coverage,phrase,exact=features[k]
        confidence=relevance.get(k,0)
        semantic=k in leads or (confidence>threshold if relevance else
                                similarities.get(k,0)>=cosine_floor and k not in generic)
        if fragment and not (exact or semantic or k in relations):continue
        if not (overview or exact or phrase or coverage>0 or k in related or k in relations or semantic or k in primary or k in headings):
            continue
        if not overview and not phrase and not exact and k not in headings and k not in supported and k not in related and k in relevance and (
                confidence<.02 and coverage<.1 and similarities.get(k,0)<.5):
            continue
        keep.append((score+confidence*1.4,k))
    keep.sort(key=lambda p:(-p[0],p[1]))
    corroborated={k for k in hints if (relevance.get(k,0)>threshold if relevance
                  else similarities.get(k,0)>=cosine_floor)}
    chosen=_mmr(rows,keep,tokens,set(words),limit,mode,writing,aspects,corroborated)
    if mode=='timeline':
        chosen.sort(key=lambda k:(rows[k]['ordinal'],rows[k]['seq']))
    if cancel and cancel():raise InterruptedError('已取消')
    result=[]
    for k in chosen:
        entry=quote(rows[k])
        if k in related or k in hints or k in leads:entry['related']=True
        if k in leads:entry['contextHint']='semantic'
        if k in hints:entry['contextHint']=hints[k]
        result.append(entry)
    reply={'items':result,'mode':mode,'methods':methods,'degraded':degraded}
    if pending:reply['indexPending']=True
    if result and mode=='answer' and not writing and not phrases and not questions:
        if absent:=_missing_concept(query,result):
            reply['unmatchedTerms']=absent
            reply['verification']='返回段落只覆盖部分检索词。复核原文或换措辞再查，不能仅凭同名确认事实。'
    if mode=='style' and result:
        ids=_coverage(db,where,args,160)
        sample=_rows(db,ids,where,args,columns)
        reply['style']=style_profile([sample[k] for k in ids if k in sample])
        methods.append('style')
    return reply
