"""One-hop reading leads from explicit names in the selected edition.

Only index a pair if a passage gives both names. A matching name is not a
fact about another passage. Keep the definition and the lead independently
readable, and never resolve an ambiguous abbreviation by frequency.
"""
from __future__ import annotations

from collections import defaultdict
import re
import unicodedata

from . import retrieval

SCHEMA="""
CREATE TABLE IF NOT EXISTS reading_names(
 term TEXT NOT NULL, counterpart TEXT NOT NULL, cid TEXT NOT NULL,
 chunk INTEGER REFERENCES chunks(idx) ON DELETE CASCADE,
 pack TEXT REFERENCES corpus_packs(pack) ON DELETE CASCADE,
 CHECK((chunk IS NULL) != (pack IS NULL)));
CREATE INDEX IF NOT EXISTS reading_prefix ON reading_names(substr(term,1,2));
CREATE INDEX IF NOT EXISTS reading_chunk ON reading_names(chunk) WHERE chunk IS NOT NULL;
CREATE INDEX IF NOT EXISTS reading_pack ON reading_names(pack) WHERE pack IS NOT NULL;
"""

# Guard the left edge so that a preceding sentence or predicate cannot be
# indexed as part of the name. Split ancient surnames and personal names have
# an explicit grammatical construction of their own.
_HAN=r'[\u3400-\u9fff]'
_CHAR=r'[\u3400-\u9fffA-Za-z0-9·-]'
_LEFT=r'(?:^|[\n\t 。,;:!?、]|[「『《“"\x27])'
_RIGHT=r'(?=$|[\n\t 。,;:!?、）」』》”"\x27)])'
_NAMES=re.compile(r'姓('+_HAN+r'{1,2})[ ,]{0,2}名('+_HAN+r'{1,3})[ ,]{0,2}(?:表?字|号)('+_HAN+r'{2,4})'+_RIGHT)
_PERSON=re.compile(_LEFT+r'('+_HAN+r'{2,4})[, ]{1,2}(?:表?字|笔名|原名|本名|别号|艺名|乳名)[「『“"]?('+
                   _HAN+r'{2,5})'+_RIGHT)
_LABEL=r'(?:又称|亦称|又名|别名|别称|另称|简称|旧称|俗称|惯称|昵称|通称|原称|原名|本名|曾用名|学名|代号|艺名|笔名|别号|外号|(?:中|英|外|译|中文|英文)(?:书|片|译)?名|下称|以下简称|缩写)'
_TITLE=r"[A-Z][A-Za-z0-9'-]*(?: (?:[A-Z][A-Za-z0-9'-]*|of|the|a|an|for|to|at|and|in|on|de|by|with)){0,7}"
_ENTITY=r'(?:'+_TITLE+'|'+_CHAR+r'{2,24})'
_OPEN=r'[「『《“"\x27]?'
_CLOSE=r'[」』》”"\x27]?'
_TERM=re.compile(_LEFT+r'(' + _ENTITY+r')'+_CLOSE+r'(?:的|[, (]{1,3}|(?=又称|又名))'
                 +_LABEL+r'(?:为|是|[: ])? *'+_OPEN+r'('+_ENTITY+r')'+_RIGHT)
_REVERSE=re.compile(_LEFT+r'('+_ENTITY+r')'+_CLOSE+r'(?:是|即|为)'+_OPEN+r'('+_ENTITY+r')'
                    +_CLOSE+r'的'+_LABEL+_RIGHT)
_RENAME=re.compile(_LEFT+r'('+_TITLE+'|'+_CHAR+r'{2,24}?) *(?:(?:在|于|因|经)[^,.!?。;\n]{1,32}?(?:后|时|中|间|有个(?:外号|别名),)|'
                   r'(?:搬到|迁至|迁往|移至)[^,.!?。;\n]{1,24},|,)?'
                   r'(?:正式|现已|后来|后|曾)?(?:更名为|改名为|改称为|改称|改叫|叫作|叫做|(?<=,)叫)'
                   +_OPEN+r'('+_ENTITY+r')'+_RIGHT)
# A short intervening clause can tell us where an alternate name is used.
_INTERVENING=re.compile(_LEFT+r'('+_ENTITY+r'),[^,。!?;\n]{1,10}?(?:简称|惯称|亦称|统称|称作|叫作|叫|写作)'
                        r'(?:为)?'+_OPEN+r'('+_ENTITY+r')'+_RIGHT)
_ACRONYM=re.compile(r'\b([A-Za-z][A-Za-z0-9-]*(?: [A-Za-z][A-Za-z0-9-]*){1,9}) *\(([A-Z][A-Z0-9]{1,8})\)')
_ENGLISH=re.compile(r'\b('+_TITLE+r') *(?:\(|,? +)(?:is |was |are |were )?(?:also )?'
                    r'(?:known as|aka|a\.k\.a\.|called|formerly|abbreviated (?:to|as)|short for|stands for|pen name|renamed|written as) +'
                    r'(?:the )?'+_OPEN+r'('+_ENTITY+r')'+r'(?![a-zA-Z0-9_-])')
_INITIALS=re.compile(r'\b(?:initials|abbreviation|acronym) +([A-Z][A-Z0-9]{1,8}) +(?:for|of) +(?:the )?('+_TITLE+r')')
_NEG=re.compile(r'并非|其实不|不是|不可|否认|误称|误传|不叫|误写|没有|谣言|假设|假如|若是|不应|并未|从未|曾误|被误|(?:not|mistaken|wrong|if|never|incorrect)\b',re.I)
_RESERVED={'我们','你们','有人','许多人','他人','本人','此人','其人','本书','今天','他们','她们','大家','古人','作者','原文','当地','这里','这种','人们'}
_MARKERS=('字','称','稱','名','外号','外號','别号','別號','叫作','叫做','缩写','縮寫','(','（','aka','a.k.a.',' known as','formerly',
          'abbreviat','short for','stands for','called','initials','acronym','renamed','pen name')
_UNSURE=re.compile(r'误[为写认]|暂无|并不|只是假|拟改|本拟|原拟|打算|计划|建议|拟定|取消更名|并没有|不曾|并未|考证|实为|有人说|据说|另一个|同名|不同的|\?|'
                   r'\b(?:neither|might|actually|supposed|intended|disputed|different)\b',re.I)


def _fold(s):
    return retrieval.normal(s).translate(retrieval.HAN_FOLD)


def _definitions(text):
    for rule in (_NAMES,_PERSON,_TERM,_REVERSE,_RENAME,_INTERVENING,_ACRONYM,_ENGLISH,_INITIALS):
        if rule is _ACRONYM and '(' not in text:continue
        if rule in (_ENGLISH,_INITIALS) and not re.search('[A-Z]',text):continue
        if rule is _NAMES and '姓' not in text:continue
        if rule is _REVERSE and '的' not in text:continue
        if rule is _INTERVENING and ',' not in text:continue
        for m in rule.finditer(text):
            context=text[max(0,m.start()-12):m.end()]
            if _NEG.search(context) or _UNSURE.search(context):continue
            if rule is _NAMES:
                yield m[1]+m[2],m[3]
            elif rule is _ACRONYM:
                # Use the initialism to find the true start of an English
                # expansion even when it is preceded by other capitalized words.
                words=m[1].split()
                if len(words)<len(m[2]):continue
                terms=words[-len(m[2]):]
                if ''.join(w[0].upper() for w in terms)==m[2]:
                    yield ' '.join(terms),m[2]
            elif rule is _PERSON:
                if re.search('^(?:[名字姓其某我他此彼又第是有]|[一二三四五六七八九十长次])|[的名]$',m[1]):continue
                if m[1].startswith(('长子','次子','同郡','小生')) or '之' in m[1][:-1]:continue
                if m[2].startswith(('迹','唤','写','为','不')) or m[2].endswith(('的','了','也罢')):continue
                if m[2].endswith('者也'):yield m[1],m[2][:-2]
                elif len(m[1])<4 or '笔名' in m[0]:yield m[1],m[2]
            elif rule is _REVERSE:yield m[2],m[1]
            elif rule in (_TERM,_INTERVENING,_RENAME):
                a,b=m[1],m[2]
                if '叫' in m[0] and not re.search(r'改叫|外号|别名|在.{1,12}(?:中|间|时)叫[作做]',m[0]):continue
                # Prefer a complete quoted name. Do not absorb an author
                # field, a title prefix or an unrelated sentence in a name.
                a=re.sub(r'^(?:本名|原名|名叫|全名|书名|原称|名为|学名|别名)','',a)
                if rule is _INTERVENING:
                    a=re.split('装有|配有|带有|中的|里的|上的|使用了',a)[-1]
                    if '外号' in a:continue
                if re.search('^(?:[名字姓其我他此彼又第是有]|变做|怎么|叫做|这[座个里]|唤名)',a):continue
                if not any(x in m[0] for x in ('(', '「','“','《','『','"','的')) and len(a)>6 and not a.isascii():continue
                yield a,b
            else:yield m[1],m[2]


def definitions(body):
    if not any(marker in body for marker in _MARKERS):return ()
    pairs=[]
    text=unicodedata.normalize('NFKC',body).translate(retrieval.HAN_FOLD)
    text=re.sub(r'(?<=[\u3400-\u9fff])[”」』](?=[\u3400-\u9fff]{1,5}的(?:英文|中文))','',text)
    for a,b in _definitions(text):
        a,b=_fold(a),_fold(b)
        if a==b or a in _RESERVED or b in _RESERVED:continue
        if not a.strip() or not b.strip() or a[-1] in '的了' or b.endswith(('的','了')):continue
        if len(a)>8 and not a.isascii() and any(s in a for s in ('至今','原是','曾经','已经','原为','这时','留下','忽然')):continue
        if min(len(a),len(b))<2 or max(len(a),len(b))>68:continue
        if any(s.isnumeric() or s in retrieval.STOP and s.isascii() for s in (a,b)):continue
        if (a,b) in pairs:continue
        pairs.append((a,b))
        if len(pairs)>=8:break
    return pairs


def save(db,pairs,*,chunk=None,pack=None):
    if pairs:
        db.executemany('INSERT INTO reading_names VALUES (?,?,?,?,?)',
                       ((k,v,cid,chunk,pack) for a,b,cid in pairs for k,v in ((a,b),(b,a))))


def _has(text,term):
    if term not in text:return False
    if not term.isascii():return True
    return re.search(r'(?<![a-z0-9_])'+re.escape(term)+r'(?![a-z0-9_])',text) is not None


def _definitions_in_scope(store,book,text,scope):
    # Use an indexed prefix followed by exact matching. Do not scan even
    # a small corpus on the first lookup. Discard over-broad expansions.
    starts=list(dict.fromkeys(text[i:i+2] for i in range(len(text)-1) if text[i].isalnum()))
    if not starts or len(starts)>160:return []
    ids=scope.get('sources') or []
    clause=' AND s.id IN ('+','.join('?'*len(ids))+')' if ids else ''
    query=('SELECT n.term,n.counterpart,n.cid,s.id,s.segments FROM reading_names n '
           'LEFT JOIN chunks c ON n.chunk=c.idx '
           'LEFT JOIN corpus_packs p ON n.pack=p.pack '
           'JOIN sources s ON s.id=coalesce(c.source,p.source) '
           'WHERE substr(n.term,1,2) IN ('+','.join('?'*len(starts))+') '
           'AND instr(?,n.term)>0 AND s.book=?'+clause+' LIMIT 25')
    with store.db() as db:
        if not db.execute('SELECT 1 FROM reading_names LIMIT 1').fetchone():return []
        matches=list(db.execute(query,[*starts,text,book,*ids]))
    if len(matches)>24:return []
    return [row for row in matches if _has(text,row[0]) and not _has(text,row[1])]


def _inside(row,scope):
    chapter=row.get('chapter')
    for label,n in (('',row['section'] if chapter is None else chapter),('section_',row['section'])):
        if scope.get(label+'start') is not None and n<scope[label+'start']:return False
        if scope.get(label+'end') is not None and n>scope[label+'end']:return False
    return True


def _context(rest):
    keys={word for word in retrieval.query_terms(rest) if len(word)>1}
    han={c for c in rest if re.fullmatch(_HAN,c) and c not in '的与了你他她是后要上来于用和及中时候请问从这为人什么哪到有谁怎么为何'}
    return keys,han


def _strength(row,alias,keys,han):
    # Prefer an independent query expression near the alternate name.
    # A name by itself cannot justify guessing an attribute or event.
    body=_fold(row['body'])
    if not _has(body,alias):return 0
    score=0
    for mention in re.finditer(re.escape(alias),body):
        nearby=body[max(0,mention.start()-120):mention.start()]+' '+body[mention.end():mention.end()+120]
        words=sum(_has(nearby,w) for w in keys)
        shared=han.intersection(nearby)
        score=max(score,4*words+(len(shared) if len(shared)>=2 else 0))
    return score


def _leads(store,book,source,scope,alias,keys,han):
    """Intersect the document scope with an indexed, bounded lexical shortlist."""
    from . import corpus, corpus_search as search
    from .store import quote
    cancel=scope.get('cancel')
    limits=tuple(scope.get(x) for x in ('start','end','section_start','section_end'))
    target=retrieval.query_terms(alias,cap=6)
    if not target:return
    terms=list(dict.fromkeys([*target,*sorted(keys)[:16],*sorted(han)[:8]]))
    with corpus.reading(store),store.db() as db,corpus.interruptible(db,cancel):
        db.execute('BEGIN')
        if search.present(db,book,[source]):
            routes=search._routes(store,db,book,[source],limits,target,12,require_all=True,cancel=cancel)
            for shard in routes:
                rows,_=search._lookup(store,shard,limits,terms,cancel)
                for row in rows:yield quote(row)
        else:
            rows,_=search._ordinary(store,db,book,[source],limits,terms,96)
            for row in rows:
                corpus._check(cancel)
                yield quote(row)


def extend(store,book,query,scope,result,limit):
    """One secondary lookup per unambiguous name. Do not follow chains."""
    if limit<2 or not 2<=len(query)<=220 or result['mode'] not in ('answer','connections'):return
    text=_fold(query)
    pairs=defaultdict(dict)
    from . import corpus
    for term,peer,cid,source,segments in _definitions_in_scope(store,book,text,scope):
        corpus._check(scope.get('cancel'))
        try:row=store.read(cid,source=source,book=book,before=0,after=0)['items'][0]
        except (corpus.ShardIdentityError,InterruptedError):raise
        except corpus.ShardUnavailable as error:
            result.update(partial=True,degraded=True)
            error.mark(result.setdefault('corpus',{}))
            return
        if not _inside(row,scope):continue
        if not any({a,b}=={term,peer} for a,b in definitions(row['body'])):continue
        pairs[term].setdefault((peer,source),(row,segments))
    choices=[k for k in pairs if len(pairs[k])==1]
    if len(choices)!=1:return
    term=choices[0]
    (alias,source),(definition,segments)=next(iter(pairs[term].items()))
    rest=text.replace(term,' ')
    if not any(c.isalnum() for c in rest):return
    keys,han=_context(rest)
    if not keys and len(han)<2:return
    try:
        ranked=[(_strength(r,alias,keys,han),r) for r in _leads(store,book,source,scope,alias,keys,han)
                if r['cid']!=definition['cid']]
    except corpus.ShardUnavailable as error:
        result.update(partial=True,degraded=True)
        error.mark(result.setdefault('corpus',{}))
        return
    if not ranked:return
    weight,lead=max(ranked,key=lambda x:x[0])
    # A single corroborating instance in a small source can still be
    # useful when the question and answer are written in two languages.
    # It remains an indirect clue, never a direct factual answer.
    if not weight:
        if segments>12:return
        unique=[r for _,r in ranked if _has(_fold(r['body']),alias)]
        if len(unique)!=1:return
        lead=unique[0]
    items=result['items']
    have={r['cid'] for r in items}
    more=[{**row,'contextHint':hint,'related':True}
          for row,hint in [(lead,'alias'),(definition,'definition')] if row['cid'] not in have]
    if not more or len(more)>=limit and items:return
    # Keep the original leaders. If space is tight, keep both ends of
    # the link together, never replace an exact phrase in a quote search.
    reserved={lead['cid'],definition['cid']}
    combined=items+more
    while len(combined)>limit:
        i=next(i for i in reversed(range(len(combined))) if combined[i]['cid'] not in reserved)
        combined.pop(i)
    result['items']=combined
    result['methods'].append('terminology')


# A short definition and the passage using the unfamiliar name often
# complement two highly similar leading passages. Prefer both only when
# their own words overlap outside the query, within the selected source.
_NAMING=re.compile(
    r'(?:原|本|署|旧|更|曾用|改|化|又|笔|艺|别|俗|外文|英[文语]?|中[文语]?|译|全|真|学)名|'
    r'[全通简俗又旧原别代合]称|缩写|代号|字号|[，,；;: ](?:字|号)|别号|外号|题[作为]|'
    r'译[作为成]|又叫|改叫|曾叫|[a-z]+名|'
    r'\b(?:abbreviat\w*|initials?|also called|known as|byline|old name|stands? for|renamed|formerly|pen name|alias|aka|'
    r'under the name|full name|short for|written as|initialism|title[ds]?|acronym|translated as)\b',re.I)
_LATIN_TAG=re.compile(r'(?<![a-zA-Z])[A-Z]{2,9}(?![a-zA-Z])')
_CONTEXT_STOP=re.compile(r'均称|(?:也|都|同样|相同)(?:叫|用|作|称|写)|同一个|重名|同名|另一|两种含义|两个意思|'
                         r'不[是叫用]|传闻|取消|提议|误[用作认传]|未[曾用改获]|撤[下回销]|'
                         r'\b(?:also uses?|another|no|never|mistake|incorrect|incorrectly|not|proposed|unrelated)\b',re.I)


def _words(text):
    return {w for w in retrieval.terms(text) if len(w)>1 and not w.isnumeric()}


def _other_endpoint(lead,query_keys,items):
    """A definition can be the strongest direct hit while its use is missing.

    Require a phrase absent from the question, as well as an independent
    part of the question not yet covered by the matched sentence. A name
    alone is insufficient. Keep ties out of the small reading window.
    """
    at,sentence=lead
    known=_words(sentence)
    more=query_keys-known
    if not more:return
    name_terms=known-query_keys
    original=items[at]
    candidates=[]
    for j,row in enumerate(items):
        if j==at or row['source']!=original['source']:continue
        text=_fold(row['body'])
        words=_words(text)
        overlap=name_terms & words
        extra=more & words
        if not (overlap and extra):continue
        # One common two-character word (e.g. 档案) is weak evidence. For
        # such a short link require a visibly delimited name in the source.
        if len(overlap)==1:
            token=next(iter(overlap))
            if len(token)<4 and not re.search(r'[(「『《“"\x27]'+re.escape(token)+r'[)」』》”"\x27]',sentence):continue
        if _CONTEXT_STOP.search(text) or _UNSURE.search(text) or _NEG.search(text):return
        candidates.append(((len(overlap),len(extra)),j))
    if not candidates:return
    candidates.sort(reverse=True)
    if len(candidates)>1 and candidates[0][0]==candidates[1][0]:return
    j=candidates[0][1]
    return j if j>=3 else None

def prefer_context(query,items):
    """Prioritize a complementary passage. Treat it as an indirect lead."""
    if len(items)<4 or len(query)>220:return False
    keys=_words(query)
    if not keys:return False
    leads=[_words(x['body'])-keys for x in items[:3]]
    anchors={}
    for i,row in enumerate(items[:10]):
        if len(row['body'])>320:continue
        for line in re.split('[。！？!?;\n；]|[.](?= |$)',row['body']):
            if not 5<=len(line)<=160:continue
            text=_fold(line)
            terms=_words(text)
            if not keys.intersection(terms):continue
            if _CONTEXT_STOP.search(text) or _NEG.search(text) or _UNSURE.search(text):return False
            if not (_NAMING.search(text) or _LATIN_TAG.search(line) and re.search('[(（:：—]',line)):continue
            shared=[(len(l.intersection(terms)),j) for j,l in enumerate(leads)
                    if i!=j and row['source']==items[j]['source'] and l.intersection(terms)]
            anchors[i]=(max(shared,default=None),text)
            break
    if len(anchors)!=1:return False
    index=next(iter(anchors))
    shared,sentence=anchors[index]
    if index<3:
        other=_other_endpoint((index,sentence),keys,items)
        if other is None:return False
        index,pivot,hint=other,index,'alias'
    elif shared:index,pivot,hint=index,shared[1],'definition'
    else:return False
    row=items.pop(index)
    if pivot==2:items[1],items[2]=items[2],items[1]
    items.insert(2,{**row,'contextHint':hint,'related':True})
    return True

