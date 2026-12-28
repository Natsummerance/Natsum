"""Passage selection and local reranking for opened web documents."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from math import isfinite

from .retrieval import DOT, normal, query_terms, terms


@dataclass(frozen=True)
class Passage:
    source: str
    title: str
    when: str
    text: str
    section: str
    page: int
    lexical: float

    def input(self):
        # Preserve room for the actual passage, even on sites with long titles.
        return '\n'.join(filter(None,(self.title[:110],self.section[:105],self.text)))[:1150]

    def result(self):
        return dict(type='passage',title=self.title,url=self.source,excerpt=self.text,
                    section=self.section,page=self.page,retrievedAt=self.when,lexical=round(self.lexical,4))


def aspects(query,questions):
    return [set(query_terms(q)) for q in (query,*(questions or [])) if q]


def shortlist(page,doc,title,topics,limit=3):
    """Keep rare hits, alternate sections and explicitly requested subquestions."""
    words=set.union(*topics)
    freq=Counter()
    rows=[]
    for p in doc.segments:
        overlap=words.intersection(terms(p.body+' '+p.heading))
        freq.update(overlap)
        rows.append((p,overlap))
    weights={word:1/(1+count/len(rows)) for word,count in freq.items()}
    ranked=[]
    for p,overlap in rows:
        matches=[sum(weights[w] for w in sorted(overlap & topic))/max(1,len(topic)) for topic in topics]
        lexical=max(matches[0],.82*max(matches))
        ranked.append((p,overlap,lexical))
    chosen=[]
    covered=set()
    while ranked and len(chosen)<limit:
        def gain(row):
            p,overlap,lexical=row
            novelty=len(overlap-covered)/max(1,len(words))
            same=any(prev.section==p.section for prev in chosen)
            distance=min((abs(prev.seq-p.seq) for prev in chosen),default=0)
            return lexical+.45*novelty-.11*same+.04*min(1,distance/4)
        p,overlap,lexical=max(ranked,key=gain)
        chosen.append(p)
        covered.update(overlap)
        yield Passage(page.url,doc.title or title,page.when,p.body,p.heading,p.page,lexical)
        # Collapse text repeated in multiple headings or boilerplate.
        key=normal(p.body)
        ranked=[r for r in ranked if r[0].body!=p.body and normal(r[0].body)!=key]


def semantic(query,passages,encoder,cancel):
    """Use one comparable score family for the whole pool or fall back atomically."""
    if not encoder or not encoder.name or not passages:return [],False
    scores=[]
    q=None
    calibrated=None
    try:
        for start in range(0,len(passages),16):
            if cancel():raise InterruptedError('已取消')
            docs=[p.input() for p in passages[start:start+16]]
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
    except (ValueError,OSError):
        return [],False
    return scores,calibrated


def select(pools,limit):
    # A second frontier can have failed independently of the first. Do not
    # compare raw cosine similarity to a reranker probability or mix in zeros.
    families={calibrated if scores else None for passages,scores,calibrated in pools if passages}
    calibrated=families=={True}
    candidates=[]
    for passages,scores,_ in pools:
        for i,part in enumerate(passages):
            row=part.result()
            if scores and len(families)==1:row['relevance']=round(scores[i],5)
            candidates.append(row)
    candidates.sort(key=lambda x:-(x.get('relevance',0)+.55*x['lexical']))
    peak=max((r.get('relevance',0) for r in candidates),default=0)
    leads={}
    accepted={}
    seen=set()
    for row in candidates:
        url=row['url']
        if url in accepted:continue
        score=row.get('relevance')
        weak=row['lexical']<=0 and (score is None or score<(.055 if calibrated else .83))
        if calibrated and score is not None and row['lexical']<.25:
            weak=weak or score<min(.09,.1*peak)
        if weak:
            leads.setdefault(url,{k:row[k] for k in ('url','title')})
            continue
        text=' '.join(normal(row['excerpt']).split())
        if text in seen:continue
        seen.add(text)
        accepted[url]=row
        if len(accepted)==limit:break
    return list(accepted.values()),[v for k,v in leads.items() if k not in accepted][:6]
