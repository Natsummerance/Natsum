"""Find inspectable conditions, steps, measurements and exceptions for transfer.

A source procedure and the proposed use may have different nouns. Recover the
source concept separately. Let the model compare constraints and decide which
links hold. A lexical cue never asserts cause, equivalence, or feasibility.
"""
from __future__ import annotations

import re
from .retrieval import HAN_FOLD, normal

_TASK = re.compile(
    r'迁移到|应用到|运用到|如何应用|举一反三|借鉴到|推广到|移植到|应用于|知识迁移|对照试验|对照实验|'
    r'\b(?:transfer|generalize|adapt|apply|extrapolate|control(?:led)? experiment)\b',re.I)
_SOURCE = re.compile(
    r'(?:把|将)([^，。！？；\n]{2,72}?)(?:迁移|应用|运用|借鉴|推广|移植)(?:到|于|至)|'
    r'\b(?:apply|transfer|adapt|generalize|extrapolate)\s+(?:the\s+)?([^.,;?!\n]{3,104}?)'
    r'\s+(?:to|for|in|onto)\s+',re.I)
_GENERIC=re.compile(r'(?:的)?(?:经验|原理|做法|办法|方法|知识|教训|技术|流程|技巧|规则|机制|思路|策略|实践者?)$|'
                    r'\s+(?:practices?|methods?|lessons?|procedure|approach|techniques?|insights?)$',re.I)
_DEICTIC=re.compile(r'^(?:这|那|以上|上述|这些|这里|这些资料|资料中|所学|本书|书中|论文中|库中|'
                     r'(?:these|those|this|our|your|its|their|it|the above|the same))$',re.I)
_MARKERS={
    'condition': re.compile(
        r'(?:当.{1,28}时|若|如果|遇到|一旦|只要|仅在|条件下|前提|以免|为防|期间)|'
        r'\b(?:if|when|provided|in case|during|requires?|in order to)\b',re.I),
    'action': re.compile(
        r'(?:首先|先将|先把|再将|然后|随后|接着|接下来|最后|开始|依次|采用|必须|需要|应当|进行|改用|通过)|'
        r'\b(?:first|then|next|finally|followed by|by using|must|should|using)\b',re.I),
    'outcome': re.compile(
        r'(?:结果|导致|从而|因此|使得|减少|增加|提高|降低|避免|以便|发现|观察到|测得|显示|达到)|'
        r'\b(?:results?|therefore|led to|resulting in|so that|reduces?|increases?|prevent|avoid|measured|observed)\b',re.I),
    'limit': re.compile(
        r'(?:除非|例外|不应|不要|不得|严禁|不宜|并非|反而|不能|无法|否则|然而|未能|只适用|失效|但(?:是|在|也|不|如果))|'
        r'\b(?:but|unless|except|however|only if|not suitable|cannot|do not|must not|otherwise|failed to)\b',re.I),
}
LABELS={'condition':'条件','action':'做法','outcome':'观察结果或目的','limit':'限制或反例'}


def source_focus(query):
    text=normal(query).translate(HAN_FOLD)
    match=_SOURCE.search(text)
    if not match:return ''
    source=_GENERIC.sub('',match[1] or match[2]).strip(' 「」“”《》')
    if len(source)<2 or _DEICTIC.fullmatch(source):return ''
    return source


def enabled(query):
    return bool(_TASK.search(normal(query).translate(HAN_FOLD)))


def cues(text):
    folded=normal(text).translate(HAN_FOLD)
    return {key for key,pattern in _MARKERS.items() if pattern.search(folded)}


def route(evidence):
    """Map roles to *existing* visible excerpts. Never cite a missing row."""
    candidates=[(row,cues(row['body'])) for row in evidence]
    selected=[]
    sources=set()
    used=set()
    for role in ('limit','condition','action','outcome'):
        options=[(i,row) for i,(row,keys) in enumerate(candidates) if role in keys]
        if not options:continue
        _,winner=min(options,key=lambda p:(p[1]['cid'] in used,p[1]['source'] in sources,p[0]))
        used.add(winner['cid'])
        sources.add(winner['source'])
        selected.append({'role':role,'cid':winner['cid'],'ref':winner['ref']})
    return {'cues':selected,'unseen':[key for key in LABELS if not any(r['role']==key for r in selected)]}
