"""Passage selection and local reranking for opened web documents."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import json
from math import isfinite
import re

from .retrieval import DOT, normal, query_terms, source_site as site, terms

SCOPE=re.compile(r'(?i)(?:^|\s)-?site:\S+')
DICTIONARY=re.compile(r'字典|词典|詞典|释义|釋義|是什么意思|怎么读|音标|例句|'
                      r'\b(?:dictionary|thesaurus|synonyms|pronunciation|word meaning)\b',re.I)
LANGUAGE_QUERY=set('字典 词典 释义 意思 翻译 解释 发音 读音 音标 例句 意义 译文 英文 汉语 英语 词语 '
                   'dictionary thesaurus meaning define definition translate translation synonym pronunciation'.split())


def _word(word):
    """Light English plural folding for matching. Never edit the quoted text."""
    if len(word)>4 and word.isascii() and word.isalpha() and word.endswith('s'):
        if word.endswith('ies'):return word[:-3]+'y'
        if word.endswith(('ches','shes','xes','sses')):return word[:-2]
        if not word.endswith(('ss','us','is')):return word[:-1]
    return word


def joined_terms(topics):
    """A publisher may write two words of the same question as a compound."""
    joined={}
    for topic in topics:
        parts=[w for w in topic if 3<=len(w)<=15 and w.isascii() and w.isalpha()]
        for left in parts:
            for right in parts:
                if left!=right:joined.setdefault(left+right,set()).update((left,right))
    return joined


def words_in(text,joined=None):
    words={_word(w) for w in terms(text)}
    if joined:
        for term in words & joined.keys():words.update(joined[term])
    return words


def meaningful(overlap,topic):
    # A common word in a long page is a lead, not corroboration of a
    # multi-part subject. Keep low-overlap readings available for review.
    matches=len(overlap & topic)
    # Three/four-character Han labels produce two/three overlapping bigrams.
    # Sharing just the common stem cannot establish an alias on its own.
    if matches==1 and 2<=len(topic)<=3 and all(
            len(word)==2 and '\u3400'<=word[0]<='\u9fff' and '\u3400'<=word[1]<='\u9fff'
            for word in topic):
        if any(left!=right and left[-1]==right[0] for left in topic for right in topic):return False
    return matches>=min(3,1+len(topic)//4)


def word_lookup(title,topics):
    """One-word translations often outrank every reading for a long foreign query."""
    return (any(len(t)>=3 for t in topics) and DICTIONARY.search(title) is not None
            and not any(t & LANGUAGE_QUERY for t in topics))


@dataclass(frozen=True)
class Passage:
    source: str
    title: str
    when: str
    text: str
    section: str
    page: int
    lexical: float
    matched: tuple = ()
    supported: bool = True
    title_relevance: float = 0

    def input(self):
        # Preserve room for the actual passage, even on sites with long titles.
        return '\n'.join(filter(None,(self.title[:110],self.section[:105],self.text)))[:1150]

    def result(self):
        row=dict(type='passage',title=self.title,url=self.source,site=site(self.source),excerpt=self.text,
                 section=self.section,page=self.page,retrievedAt=self.when,lexical=round(self.lexical,4))
        if self.matched:row['matchedQuestions']=list(self.matched)
        return row


def aspects(query,questions):
    return [{_word(w) for w in query_terms(SCOPE.sub(' ',q))} for q in (query,*(questions or []))]


def shared_subject(topics):
    """Look for a recurring part of the main topic, without a subject dictionary."""
    counts=Counter(w for topic in topics for w in topic if w in topics[0] and len(w)>1)
    peak=max(counts.values(),default=0)
    if peak<3 or peak*3<len(topics)*2:return set()
    return {w for w,count in counts.items() if count==peak}


def shortlist(page,doc,title,topics,limit=3):
    """Keep rare hits, alternate sections and explicitly requested subquestions."""
    words=set.union(*topics)
    joined=joined_terms(topics)
    subject=shared_subject(topics)
    dictionary=word_lookup(doc.title or title,topics)
    title_words=words.intersection(words_in(doc.title or title,joined))
    title_score=max(len(title_words&t)/max(1,len(t)) for t in topics)
    freq=Counter()
    headings={}
    rows=[]
    for p in doc.segments:
        # Headings help find a passage, but a repeated section label alone
        # cannot substantiate a quote or answer a subquestion.
        overlap=words.intersection(words_in(p.body,joined))
        if p.heading not in headings:
            headings[p.heading]=words.intersection(words_in(p.heading,joined))
        freq.update(overlap)
        rows.append((p,overlap))
    weights={word:1/(1+count/len(rows)) for word,count in freq.items()}
    ranked=[]
    for p,overlap in rows:
        matches=[sum(weights[w] for w in sorted(overlap & topic))/max(1,len(topic)) for topic in topics]
        lexical=max(matches[0],.82*max(matches))
        context=max(len(headings[p.heading]&t)/max(1,len(t)) for t in topics)
        ranked.append((p,overlap,lexical,context))
    chosen=[]
    covered=set()
    while ranked and len(chosen)<limit:
        def gain(row):
            p,overlap,lexical,context=row
            novelty=len(overlap-covered)/max(1,len(words))
            same=any(prev.section==p.section for prev in chosen)
            distance=min((abs(prev.seq-p.seq) for prev in chosen),default=0)
            return lexical+.12*context+.45*novelty-.11*same+.04*min(1,distance/4)
        p,overlap,lexical,context=max(ranked,key=gain)
        chosen.append(p)
        covered.update(overlap)
        labels=title_words|headings[p.heading]
        def supports(t):
            return meaningful(overlap,t) or (
                2<=len(t)<=3 and t<=labels and len(overlap&t)==1 and
                all(len(w)==2 and '\u3400'<=w[0]<='\u9fff' for w in t)) or (
                len(overlap&t)>=2 and len(labels&t)>=2 and meaningful(overlap|labels,t))
        matched=tuple(i for i,t in enumerate(topics) if i and supports(t))
        in_scope=not subject or bool(subject & (overlap|labels))
        supported=in_scope and not dictionary and (bool(matched) or supports(topics[0]))
        yield Passage(page.url,doc.title or title,page.when,p.body,p.heading,p.page,lexical,
                      matched,supported,max(title_score,context))
        # Collapse text repeated in multiple headings or boilerplate.
        key=normal(p.body)
        ranked=[r for r in ranked if r[0].body!=p.body and normal(r[0].body)!=key]


def semantic(query,passages,encoder,cancel):
    """Keep completed batches on transport failure, never use malformed scores."""
    if not encoder or not encoder.name or not passages:return [],False
    scores=[]
    q=None
    calibrated=None
    try:
        while len(scores)<len(passages):
            if cancel():raise InterruptedError('已取消')
            start=len(scores)
            docs=[p.input() for p in passages[start:start+16]]
            # The local gateway caps both document count and UTF-8 payload
            # size. Split a large batch without discarding any passage.
            while len(docs)>1 and len(json.dumps([query[:900],*docs],ensure_ascii=False).encode())>65400:
                docs.pop()
            values=encoder.rerank(query,docs)
            if calibrated is None:calibrated=values is not None
            if calibrated!=(values is not None):return [],False
            if not calibrated:
                if q is None:q=encoder.query(query)
                values=[DOT(q,vec) for vec in encoder.embed(docs)]
            if len(values)!=len(docs) or not all(map(isfinite,values)):return [],False
            scores.extend(values)
    except InterruptedError:
        raise
    except OSError:
        if scores:return scores+[None]*(len(passages)-len(scores)),calibrated
        return [],False
    except (ValueError,TypeError,KeyError):
        return [],False
    return scores,calibrated


def select(pools,limit):
    # A later fetch can lose the encoder. Keep actual scores and leave
    # unjudged passages to the lexical gate. If the encoder itself changed,
    # merge ranks, never compare raw cosine and reranker probabilities.
    families={calibrated for _,scores,calibrated in pools if scores}
    floors={True:.055,False:.83}
    ranks={}
    if len(families)>1:
        for family in families:
            values={s for _,scores,kind in pools if kind==family for s in scores
                    if s is not None and s>=floors[family]}
            ranks[family]={s:8/(8+i) for i,s in enumerate(sorted(values,reverse=True))}
    candidates=[]
    peak=0
    for passages,scores,calibrated in pools:
        for i,part in enumerate(passages):
            row=part.result()
            quality=.55*row['lexical']+.16*part.title_relevance
            if scores and scores[i] is not None:
                value=scores[i]
                row['relevance']=value
                if calibrated:peak=max(peak,value)
                if ranks:
                    row['relevanceMethod']='rerank' if calibrated else 'cosine'
                    quality+=ranks[calibrated].get(value,0)
                else:quality+=value
            candidates.append((quality,part.supported,calibrated,row))
    candidates.sort(key=lambda x:-x[0])
    leads={}
    accepted={}
    seen=set()
    eligible=[]
    for quality,supported,calibrated,row in candidates:
        url=row['url']
        score=row.get('relevance')
        weak=(not supported or row['lexical']<=0) and (score is None or score<floors[calibrated])
        if calibrated and score is not None and row['lexical']<.25:
            weak=weak or score<min(.09,.1*peak)
        if weak:
            leads.setdefault(url,{k:row[k] for k in ('url','title','site')})
            continue
        if score is not None:row['relevance']=round(score,5)
        eligible.append((quality,row,' '.join(normal(row['excerpt']).split())))
    counts=Counter()
    covered=set()
    while eligible and len(accepted)<limit:
        def gain(candidate):
            quality,row,text=candidate
            new_questions=set(row.get('matchedQuestions',()))-covered
            return quality+.17*len(new_questions)-.14*counts[row['site']]-.22*(text in seen)
        _,row,text=max(eligible,key=gain)
        url=row['url']
        # Distinct reports can quote an identical statement. Only whole
        # documents are deduplicated; prefer a different passage when possible.
        eligible=[c for c in eligible if c[1]['url']!=url]
        accepted[url]=row
        counts[row['site']]+=1
        covered.update(row.get('matchedQuestions',()))
        seen.add(text)
    return list(accepted.values()),[v for k,v in leads.items() if k not in accepted][:6]
