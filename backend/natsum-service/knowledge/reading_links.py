"""Short-range reading links between already selected passages."""
from __future__ import annotations

from collections import defaultdict
import re

from . import retrieval

_EDGE=re.compile(r'^\s*(?:#+|[「『《“"])|[」』》”"]\s*$')
_SUFFIX=re.compile(r'\s*\([^()]{1,42}\)$')
_BAD=re.compile(r'https?://|[。！？!?；;]|^[-=\s0-9_.]+$|^(?:章节|第.{1,10}[回节章篇]|目录|引言|序言|说明|附录|概述|摘要|来源|结论|'
                r'chapter|section|introduction|overview|summary|appendix|abstract|references)(?:\s|$)',re.I)
_NEGATIVE=re.compile(r'误传|并非|无关|误称|不同于|未证实|传闻|尚无|不相干|\b(?:not|mistaken|unrelated|unverified|unconfirmed|rumou?red)\b',re.I)


def _fold(text):
    return ' '.join(retrieval.normal(text).translate(retrieval.HAN_FOLD).split())


def _labels(row):
    # Match explicit section and document titles, including a separate
    # first title line in otherwise unstructured plain text. Never treat
    # a sentence at a later chunk boundary as a new document title.
    fields=[row.get('heading',''),row.get('title','')]
    first,split,rest=row['body'].partition('\n')
    if row.get('seq')==0 and split and rest.strip():fields.insert(0,first)
    for name in fields:
        if not 2<=len(name.strip())<=90:continue
        title=_EDGE.sub('',_fold(name)).strip()
        if _BAD.search(title):continue
        key=_SUFFIX.sub('',title).strip()
        if (not 2<=len(key)<=84 or key in retrieval.STOP
                or len(key)<4 and not retrieval.CJK.search(key) or key.endswith('.')):continue
        yield key


def _mentions(label,body):
    if label not in body:return False
    left=r'(?<![a-z0-9_])' if label[0].isascii() and label[0].isalnum() else ''
    right=r'(?![a-z0-9_])' if label[-1].isascii() and label[-1].isalnum() else ''
    return re.search(left+re.escape(label)+right,body) is not None


def _keys(text):
    return {w for w in retrieval.terms(text) if len(w)>1 and not w.isdigit()}


def prefer_links(query,items):
    """Keep the first hit and surface a single complementary source pair."""
    if len(items)<=3 or len({r['source'] for r in items[:12]})<2:return False
    question=_fold(query)
    words=_keys(question)
    if len(words)<2:return False
    rows=items[:12]
    phrases=[_fold(row['body']) for row in rows]
    matches=[_keys(text)&words for text in phrases]
    owners=defaultdict(set)
    for i,row in enumerate(rows):
        for label in _labels(row):owners[label].add(i)
    labels=[set() for row in rows]
    for key,hits in owners.items():
        if len(hits)==1:labels[next(iter(hits))].add(key)
    # Multiple occurrences of a label in the candidate window leave its
    # referent unclear. Two named documents may be a comparison, not a link.
    named=[i for i,group in enumerate(labels) if any(_mentions(key,question) for key in group)]
    if len(named)!=1:return False
    anchor=named[0]
    text=phrases[anchor]
    if _NEGATIVE.search(text):return False
    linked=[]
    for i,group in enumerate(labels):
        if rows[i]['source']==rows[anchor]['source']:continue
        length=max((len(key) for key in group if _mentions(key,text)),default=0)
        if not length:continue
        extra=matches[i]-matches[anchor]
        if anchor>1 and not extra:continue
        # Prefer extra question words, then the more specific link, then
        # the original ranking. Matching alone never proves an assertion.
        linked.append((len(extra),min(length,20),-i))
    if not linked:return False
    target=-max(linked)[2]
    if max(anchor,target)<3:return False
    # Preserve the first result in every case. Move the minimum number of
    # passages. Retain the identity, body and location of both endpoints.
    priority={0,anchor,target}
    if len(priority)<3:priority.add(1)
    if target>=3:
        items[target]={**items[target],'related':True,'contextHint':'reference'}
    items[:]=[items[i] for i in sorted(priority)]+[row for i,row in enumerate(items) if i not in priority]
    return True
