"""Local second reading of the model's proposed sources, never a write decision.

The title, opening and best matching passage are returned separately so an agent
can inspect both incidental mentions and valuable material under a broad title.
Only the supplied snapshots are read. Nothing in a page can change the brief.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
import re
from urllib.parse import urlsplit

from . import collection_scope, identity, web
from .retrieval import CJK, HAN_FOLD, _even, normal
from .web_evidence import aspects, meaningful, site, words_in


_SCOPE=re.compile(
    r'范围(?:只限于?|仅限于?|只要|仅要|是|为|包括)?|聚焦(?:于)?|侧重(?:于)?|重点(?:关注|是|看)?|具体包括|'
    r'\b(?:focus(?:ing)? on|scope(?: is)?|specifically|covering|including)\b',re.I)
_TOPIC=re.compile(r'题材|主题|专题|围绕|真实|筛选|甄别|原始资料|一手|不同站点|多个网站|'
                  r'\b(?:topic|subject|filter|primary|authentic|first[- ]hand|several sites)\b',re.I)
_INCLUDE=re.compile(
    r'(?:不要|无需|不必|不用|别|请勿|不)(?:刻意|特意|再)?(?:排除|过滤掉?|避开|剔除|禁止|拒绝|限制|局限于?|只|仅)|'
    r"\b(?:do not|don['’]t|never|no need to)\s+(?:exclude|avoid|filter out|remove|reject)\b",re.I)
_EXCLUDE=re.compile(
    r'排除|不含|过滤掉|不收|不要|别用|不用|请勿|避免|避开|剔除|禁止|拒绝|'
    r"\b(?:exclude|excluding|avoid|no|without|(?:do not|don['’]t|never) (?:include|use|collect|cite))\b",re.I)
_CLAUSE=re.compile(r'[,，。！？!?；;\n]|[.](?=\s|$)|但(?:是)?|不过|允许|保留|\b(?:but|however|keep|allow)\b',re.I)
_PREFERENCE=re.compile(r'优先|只看|只收|仅收|只选|去重后|只用|'
                       r'\b(?:prefer(?:ring|ably)?|only (?:use|take|collect|include)|sources? only)\b',re.I)
_TASK=re.compile(
    r'(?:帮我|给我|我想|我要|本机|本地|收集|建立|创建|写作|建[个一份套]+|新建|知识库|素材库|语料库|资料库|'
    r'真实经历|亲身经历|真实|实际|优先|中英文|中文|英文|题材|主题|范围|怎样|如何|'
    r'工作记录|工艺记录|记录|资料|报道|采访|人物|来源|原文|网站|去重|联网|搜索|下载|'
    r'只要|只限|想写|写一[部个篇]|只看|只限于|只包括)|'
    r'\b(?:collect|create|build|research|library|knowledge base|corpus|collection|references?|'
    r'documents?|articles?|reports?|records?|sources?|real|account|interviews?|write|story)\b',re.I)
_PROMOTION=re.compile(
    r'广告推广|推广合作|商业推广|付费推广|品牌推广|网红打卡|爆款推荐|必打卡|限时优惠|领券下单|立即抢购|'
    r'点击购买|扫码下单|咨询报价|购物攻略|特惠套餐|'
    r'\b(?:sponsored (?:content|post|article)|paid partnership|advertorial|buy now|book now|'
    r'shop now|add to cart|limited.time (?:deal|offer)|promo code|order today)\b',re.I)
_ADVERTS=re.compile(r'广告|营销|推广|导流|商业宣传|带货|软文|'
                    r'\b(?:ads?|advertis\w*|marketing|promotions?|promotional|sponsored|sales)\b',re.I)
_FICTION=re.compile(r'小说|虚构|连载|\b(?:fiction|novels?|fictional|short stories)\b',re.I)
_STORY=re.compile(r'小说连载|小说阅读|原创小说|短篇小说|虚构故事|'
                  r'\b(?:short story|fictional story|a novel|serial fiction)\b',re.I)
_REFERENCE=re.compile(r'百科|wikipedia|encyclop(?:ae|e)dia',re.I)
_HOME=re.compile(r'(?:index|default|home)(?:\.(?:html?|php|aspx?))?$',re.I)
_LINK=re.compile(r'(?:https?://|(?<![a-z0-9_])-?site[:：]\s*)[^\s，。；、！？]+',re.I)
_BOUNDARY=re.compile(r'[。！？；\n]|[.!?;](?=\s|$)')
_PARTICLES=frozenset('的了是在和与及或')


@dataclass(frozen=True)
class _Snapshot:
    stamp:tuple
    title:str
    segments:tuple
    navigation:bool
    length:int
    signature:tuple
    fingerprint:identity.Fingerprint|None
    total:int


def _stamp(page):
    return page.url,page.kind,page.encoding,sha256(page.data).digest()


def snapshot(page,doc,*,topics=(),cancel=None):
    """Optional per-turn cache from the same (page, doc) pair, useful for PDFs."""
    rows=doc.segments
    parts=_even(rows,52)
    if len(rows)>len(parts) and topics:
        # A brief mention can fall between the structural samples. Preserve
        # each angle's strongest literal candidate for the closer reading.
        best={}
        seen={p.seq for p in parts}
        for i,part in enumerate(rows):
            if i%32==0:_check(cancel)
            text=normal(part.body).translate(HAN_FOLD)
            for index,keys in enumerate(topics):
                hits=sum(w in text for w in keys)
                if hits>best.get(index,(0,))[0]:best[index]=(hits,part)
        for _,part in best.values():
            if part.seq in seen:continue
            seen.add(part.seq)
            parts.append(part)
        parts.sort(key=lambda p:p.seq)
    signature=identity.shingles(doc)
    # Shingle comparison intentionally abstains on short texts. In this
    # case report an exact normalized body match across different wrappers.
    length=sum(len(p.body) for p in rows)
    digest=identity.fingerprint(doc,cancel=cancel) if not signature and length<=32768 else None
    return _Snapshot(_stamp(page),doc.title,tuple(parts),web.is_index(doc),
                     length,signature,digest,len(rows))


def _subject(value):
    topic=aspects(_TASK.sub(' ',value),())[0]
    return {w for w in topic if len(w)>1 and not w.isdecimal() and
            not (CJK.match(w) and set(w)&_PARTICLES)}


def requested(brief):
    """Only request a second reading for a topic, scope or sourcing preference."""
    plain=_INCLUDE.sub(' ',collection_scope.request_text(brief))
    return bool(_TOPIC.search(plain) or _SCOPE.search(plain) or _PREFERENCE.search(plain)
                or _EXCLUDE.search(plain) or plain!=collection_scope.without_source_filters(plain))


def _topics(brief,questions):
    # Only enumerate angles explicitly requested by the user. A translation
    # or an exploratory subquery can locate a useful passage without turning
    # into a new constraint on the collection.
    text=_INCLUDE.sub(' ',_LINK.sub(' ',brief[:4096].translate(HAN_FOLD)))
    # A local exclusion must not swallow the next subject, e.g. "不要用
    # 个人文件，主题是营销广告". Quoted subjects are still useful for matching.
    excluded=[line[m.end():] for line in _CLAUSE.split(collection_scope.request_text(text))
              if (m:=_EXCLUDE.search(line))]
    positive=[]
    for line in re.split(r'[。！？!?；;\n]|[.](?=\s|$)',text):
        chunks=[_EXCLUDE.split(part,maxsplit=1)[0] for part in re.split('[,，]',line)]
        positive.append(_PREFERENCE.split('，'.join(chunks),maxsplit=1)[0])
    angles={}
    for line in positive:
        marker=_SCOPE.search(line)
        if not marker:continue
        clause=line[marker.end():].strip(' :：,，')
        for raw in re.split(r'[,，、]|以及|(?<=[\u3400-\u9fff])[和与](?=[\u3400-\u9fff])|\b(?:and|or)\b',clause):
            value=raw.strip()
            if re.search(r'(?:怎样|如何)',value):
                before,after=re.split('怎样|如何',value,maxsplit=1)
                if before.endswith(('里','中','内')) and len(after)>=2:value=after
            if 1<len(value)<=72 and (keys:=_subject(value)):angles[value]=keys
            if len(angles)>=8:break
        if len(angles)>=8:break
    topics=[_subject(' '.join(positive)),*angles.values()]
    if isinstance(questions,(list,tuple)):
        topics.extend(_subject(q[:500]) for q in questions[:6] if isinstance(q,str))
    return angles,[t for t in topics if t],' '.join(excluded)


def _check(cancel):
    if cancel and cancel():raise InterruptedError('已取消')


def _windows(body):
    # Keep offsets in the exact text seen by the importer. Overlap reduces
    # boundary loss for compound terms without joining unrelated sentences.
    width=185 if body.isascii() else 150
    start=0
    while start<len(body):
        end=min(len(body),start+width)
        if end<len(body):
            cuts=[m.end() for m in _BOUNDARY.finditer(body,start+width*2//3,end)]
            if cuts:end=cuts[-1]
        yield start,body[start:end]
        if end>=len(body):break
        start=end-38


def _inspect(snap,url,topics,angles,excluded,cancel):
    risks=[]
    title=snap.title[:140]
    first=snap.segments[0].body[:96] if snap.segments else ''
    row=dict(url=url,site=site(url),title=title,opening=first,excerpt='',risks=risks)
    if len(snap.segments)<snap.total:
        row.update(sampledSegments=len(snap.segments),totalSegments=snap.total)
    address=urlsplit(url)
    tail=address.path.strip('/')
    if snap.navigation:risks.append('目录或正文过短')
    elif not address.query and (not tail or _HOME.fullmatch(tail)):
        risks.append('站点入口，核对是否为单篇原文')
    promotional=bool(_ADVERTS.search(excluded))
    if promotional and (signal:=_PROMOTION.search(title)):
        risks.append('标题含推广线索')
        row['cue']=signal[0]
    if _FICTION.search(excluded) and _STORY.search(title):risks.append('标题含虚构文体标记')
    if collection_scope.encyclopedia(url):row['sourceType']='encyclopedia'

    vocabulary=set().union(*topics)
    def matches(keys):
        return any(meaningful(keys,t) for t in topics)

    observed=set()
    found={}
    distinct=set()
    best=None
    markers=[]
    scripts=Counter()
    for part in snap.segments:
        _check(cancel)
        if promotional and len(markers)<2:
            markers.extend(m[0] for m in _PROMOTION.finditer(part.body))
        for start,text in _windows(part.body):
            keys=words_in(text)
            scripts.update(bool(CJK.match(w)) for w in keys if w.isalpha())
            keys&=vocabulary
            observed.update(keys)
            if matches(keys):distinct.add(part.seq)
            hits=[q for q,t in angles.items() if meaningful(keys,t)]
            score=(len(hits),max((len(keys&t)/len(t) for t in topics),default=0),
                   len(keys),len(text.strip()))
            for name in hits:
                strength=len(keys&angles[name])
                if name not in found or strength>found[name][0]:
                    found[name]=(strength,part.seq,start,text)
            if best is None or score>best:
                best=score
                row.update(excerpt=text,seq=part.seq,section=part.section,start=start,end=start+len(text))
                shown=hits
                if part.page:row['page']=part.page
                else:row.pop('page',None)
    if markers and 'cue' not in row:
        row['cue']=markers[0]
        if len(markers)>1 or markers[0] in first:risks.append('正文含推广线索')
    if row['excerpt'].startswith(first):row.pop('opening')
    if angles:
        located=set(shown if best else ())
        # A second angle can be far from the representative passage. Keep
        # a bounded, independently locatable witness for the selector.
        for q in angles:
            if q not in found or q in located:continue
            _,seq,start,text=found[q]
            also=[k for k,v in found.items() if v[1:3]==(seq,start)]
            row.setdefault('otherExcerpts',[]).append(
                dict(seq=seq,start=start,end=start+len(text),excerpt=text,angles=also))
            located.update(also)
            if len(row['otherExcerpts'])>=2:break
        row['matchedAngles']=[q for q in angles if q in located]
    if topics and snap.segments:
        title_match=matches(words_in(title))
        lead_match=matches(words_in(first))
        script=next(iter(scripts.most_common(1)),(None,))[0]
        if not distinct:
            if title_match:risks.append('题名命中，正文待核')
            elif script is not None and not any(bool(CJK.match(w))==script for w in vocabulary):
                risks.append('跨语种待核')
            elif observed:risks.append('正文词面线索弱')
            else:risks.append('未见同词，核对语义')
        elif not title_match and not lead_match and len(distinct)==1 and snap.length>950:
            risks.append('仅局部提及，核对是否切题')
    return row


def review(brief,pages,*,existing=(),questions=(),snapshots=None,cancel=None):
    """Review only this selection. Existing URLs affect counts, not text coverage.

    Risks are prompts for the selector, never filters or assertions of truth.
    No fetch, model, database access, or mutation of the original snapshots.
    """
    _check(cancel)
    angles,topics,excluded=_topics(brief,questions)
    selected=dict(pages)
    total=set(existing)|set(selected)
    domains={site(u) for u in total}
    references={u for u in total if collection_scope.encyclopedia(u)}
    risks=[]
    rows=[]
    found=set()
    earlier=[]
    for url,page in selected.items():
        _check(cancel)
        try:
            if not page or page.url!=url or not page.data:raise ValueError('快照不符')
            snap=(snapshots or {}).get(url)
            if not snap or snap.stamp!=_stamp(page):
                snap=snapshot(page,web.page_document(page),topics=topics,cancel=cancel)
        except InterruptedError:raise
        except (ValueError,OSError):
            rows.append(dict(url=url,site=site(url),title='',opening='',excerpt='',risks=['无可复核正文']))
            continue
        row=_inspect(snap,url,topics,angles,excluded,cancel)
        for previous,other in earlier:
            same=snap.stamp[-1]==other.stamp[-1]
            exact=(snap.fingerprint and other.fingerprint and
                   identity.equivalent(snap.fingerprint,other.fingerprint))
            if not same and not exact and not identity.similar(snap.signature,other.signature):continue
            row['similarTo']=previous
            row['risks'].append('页面字节相同' if same else '正文高度重合')
            if site(url)!=site(previous) and '跨站疑似转载' not in risks:risks.append('跨站疑似转载')
            break
        earlier.append((url,snap))
        found.update(row.get('matchedAngles',()))
        rows.append(row)
    if len(total)>1 and len(domains)==1 and not re.search(r'(?<!\S)site:',brief,re.I):
        risks.append('仅一个站点')
    if references and collection_scope.reference_only(brief):risks.append('指定来源范围不含百科')
    elif references and (len(references)==len(total) or len(references)>=2 and
                         len(references)*2>=len(total)) and not _REFERENCE.search(brief):
        risks.append('百科占比高')
    missing=[q for q in angles if q not in found]
    if missing and rows:risks.append('本批有角度未见字面命中')
    _check(cancel)
    return dict(items=rows,risks=risks,angles=list(angles),unmatchedAngles=missing,
                articleCount=len(total),siteCount=len(domains),referenceCount=len(references),
                nonReferenceSiteCount=len({site(u) for u in total-references}),untrusted=True)
