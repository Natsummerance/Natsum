"""Compare a draft with individual passages. No model, score or target style.

Single sentences are much more variable than the median sentence of a scene.
Estimate a band for the same statistic on similar-sized, distinct passages
instead. A difference is a reason to inspect a passage, never a reason to
change a fact, invent a speaker or force the output toward a numerical goal.
"""
from __future__ import annotations

from collections import Counter
from statistics import median
import re
import unicodedata

from .retrieval import CJK


def _script(part):
    # Don't compare word lengths across writing systems. Kana remains a
    # useful signal for Japanese even when most of the text is kanji.
    scripts=Counter()
    for token in part.tokens[:384]:
        if token.key and token.key[0].isalpha():
            scripts[unicodedata.name(token.key[0],'').partition(' ')[0]]+=1
    n=sum(scripts.values())
    if not n:return ''
    if scripts['HIRAGANA']+scripts['KATAKANA']>=.06*n:return 'KANA'
    script,count=scripts.most_common(1)[0]
    return script if count>=.7*n else ''


# Require evidence of a *shared* written language when one script spans
# several languages. Ambiguous cases keep descriptive observations only.
_MARKERS={
    'en':'the and of to his my with for her it that was from there who then their your',
    'fr':'le la les est de sur dans pour et par des un une avec qui son ses aux pas',
    'de':'der die das den und mit von zu im dem für ist ein sie auf nicht einer',
    'es':'el en de la que los las del por con su una al para sus se más pero',
    'pt':'as os uma por de com que dos das não um ao sua ele para sem ela',
    'it':'di il gli le in con si per dei una sono alla che del non della',
}
_LEXICON={lang:frozenset(markers.split()) for lang,markers in _MARKERS.items()}


def _language(part,script):
    if script!='LATIN':return script
    words=Counter(t.key for t in part.tokens)
    leaders=sorted(((sum(min(3,words[w]) for w in markers),lang)
                    for lang,markers in _LEXICON.items()),reverse=True)
    return leaders[0][1] if leaders[0][0]>=6 and leaders[0][0]>=leaders[1][0]+2 else ''


def _quartiles(values):
    ordered=sorted(values)
    def at(q):
        x=q*(len(ordered)-1)
        i=int(x)
        return ordered[i]+(ordered[min(i+1,len(ordered)-1)]-ordered[i])*(x-i)
    return at(.25),at(.5),at(.75)


def _measures(part):
    count=len(part.tokens)
    lengths=[end-start for start,end in part.sentences]
    lower,middle,upper=_quartiles(lengths)
    voice=[n for n in part.quote_sizes if n]
    # A mean over all quotes would over-weight a single monologue.
    return dict(medianSentence=middle,spread=upper-lower if len(lengths)>=8 else None,
                clause=median(b-a for a,b in part.clauses),quoted=part.quoted/count,
                speech=median(voice) if len(voice)>=4 else None,
                turns=100*sum(label=='转折' for label,m in part.cues)/count if count>=220 else None)


# Family, label, minimum material gap, relative gap, low and high prompts.
# Use at most one observation per family. Numbers are descriptive, not goals.
_FEATURES={
    'medianSentence':('pace','句长中位',2,.11,
        '试把同一动作的几步连起来，等视线转移再断句。',
        '试在动作与后果之间断开一句，让转折有停顿。'),
    'spread':('pace','句长变化',3,.16,
        '试让从句接住连贯动作，再用一句短话截断。',
        '检查最长的一句是否挤进了几个人的动作。'),
    'clause':('pace','分句长度中位',1,.14,
        '读一遍连续停顿处，试把零碎修饰并入动作。',
        '试在观察对象改变处加一次停顿。'),
    'quoted':('voice','引语占比',.07,.14,
        '若场景允许，试让人物自己道出一层意图，再用动作回应。',
        '试用旁人的动作接住一轮话，删去重复解释。'),
    'speech':('voice','引语长度中位',3,.2,
        '试留一句没有立即被打断的话，让语气有转折。',
        '试把长解释改成追问和回应，保留说话人的分寸。'),
    'turns':('link','转折标记',.15,.2,
        '核对原句怎样从预期转到意外，按新情节调整承接。',
        '检查哪里已由动作显出反差，可以省掉明说的转折。'),
}


def _display(key,value,unit):
    if key=='quoted':return f'{value:.0%}'
    number=f'{value:.2f}'.rstrip('0').rstrip('.')
    if key=='turns':return f'每百{unit} {number} 处'
    return f'{number} {unit}'


def compare(parts,draft,check):
    """Report only material departures, skipping unstable or sparse estimates."""
    size=len(draft.tokens)
    if size<96 or len(draft.sentences)<5 or len(parts)<6:return None
    script=_script(draft)
    language=_language(draft,script)
    if not script or not language:return None
    match=[]
    seen=set()
    for part in parts:
        check()
        n=len(part.tokens)
        if n<96 or n*3<size or n>3*size or len(part.sentences)<5:continue
        if _script(part)!=script or _language(part,script)!=language:continue
        # Repeated extracts from separate editions do not supply more evidence.
        keys=tuple(t.key for t in part.tokens)
        if keys in seen:continue
        match.append(_measures(part))
        seen.add(keys)
    if len(match)<6:return None
    unit='字' if any(CJK.match(t.key) for t in draft.tokens) and script in ('CJK','KANA','HANGUL') else '词'
    draft_values=_measures(draft)
    options=[]
    for key,(family,label,floor,relative,low,high) in _FEATURES.items():
        x=draft_values[key]
        if x is None:continue
        values=[row[key] for row in match if row[key] is not None]
        if len(values)<max(6,len(match)//2):continue
        q1,typical,q3=_quartiles(values)
        if q1<=x<=q3:continue
        # A mixed collection with a wide natural spread warrants more caution.
        scale=max(floor,relative*typical,(q3-q1)*.6)
        shift=abs(x-typical)/scale
        # Do not infer a habit from the absence of one expected word.
        if shift<1 or key=='turns' and abs(x-typical)*size/100<3:continue
        adjective={'medianSentence':('偏短','偏长'),'spread':('较小','较大'),
                   'clause':('偏短','偏长'),'quoted':('偏低','偏高'),
                   'speech':('偏短','偏长'),'turns':('较少','较多')}[key][int(x>typical)]
        note=(f'{label}{adjective}（草稿 {_display(key,x,unit)}，'
              f'{len(values)} 段的中位数为 {_display(key,typical,unit)}）。{low if x<typical else high}')
        options.append((shift,family,dict(measure=key,count=len(values),draft=x,median=typical,
                                         p25=q1,p75=q3,action=note)))
    strongest={}
    for _,family,item in sorted(options,key=lambda v:-v[0]):strongest.setdefault(family,item)
    return dict(passages=len(match),differences=list(strongest.values()))

# These are cues to re-read, not claims of physical state, contradiction or
# ownership. Keep only recurrent phrases in different sentences, with at
# least two nearby state/action cues. The draft stays outside the index.
_MOVE=re.compile(
    r'移至|移到|送往|藏在|收进|放置|留在|交还|'
    r'[放搁擱摆擺压壓挂掛夹夾塞藏收插锁鎖存停留摆拿拣撿抽取拔捡拾掏翻递遞接交还歸归换換借丢丟移搬挪捧送还還扶拎提带帶拉抬推抱托举舉搀攙解系穿脫脱装裝开開关關]'
    r'(?:下|上|进|進|入|出|走|到|给|給|在|回|起|着|著|了|过|過|来|來|去|好)?|'
    r'\b(?:put|placed?|sets?|lay|laid|hidden|hid|hide|kept|left|held|hold|takes?|took|'
    r'gave|give|handed|carry|carried|moved?|stored?|locked?|found|picked|brought|'
    r'returns?|returned|closed?|opened?|wore|removes?|removed|pulled|tucked|slipped)\b',re.I)
_EDGE=set('的之是这這那他她它你我们們了地得着著过過给給再才被把将將又从從往自去来來上在下里裡中时時有就只也还還并並不和与與个個正没沒却卻一两兩说道說问問')
_DETERMINER=re.compile(r'(?:[把将將被这這那一两兩几幾][\u3400-\u9fff]{0,2}|\b(?:the|his|her|their|a|an|my)\s+)$',re.I)
_MOTION=re.compile(r'[从從][^，。！？,.;:!?]{1,10}$|(?:in|from|under|onto|into|beneath|behind|by)\s+$',re.I)
_POSITION=re.compile(r'[在入进進回到下上出]|\b(?:into|in|under|behind|onto|over|inside|beneath)\b',re.I)
_IGNORE=set('about after again also any away back before behind could down else every from have into just later more '
            'near next only other over said same some still such than that them then there these they this their those '
            'through time under very what when where which while with would your'.split())


def _mentions(part):
    words=part.tokens
    for sentence,(lo,hi) in enumerate(part.sentences,1):
        start,end=words[lo].start,words[hi-1].end
        cues=list(_MOVE.finditer(part.body,start,end))
        if not cues:continue
        cursor=0
        for i in range(lo,hi):
            token=words[i]
            left=token.start
            while cursor<len(cues) and cues[cursor].end()<left-24:cursor+=1
            if cursor==len(cues) or cues[cursor].start()>token.end+24:continue
            if not token.key.isalpha() or token.key in _EDGE or token.key in _IGNORE:continue
            cjk=bool(CJK.match(token.key))
            if not cjk and not 4<=len(token.key)<=24:continue
            for j in range(i,min(hi,i+(4 if cjk else 1))):
                last=words[j]
                if j>i and (words[j-1].end!=last.start or not CJK.match(last.key)):break
                if cjk and (j==i or last.key in _EDGE):continue
                right=last.end
                if right-left>24:break
                nearest=None
                for k in range(cursor,min(cursor+32,len(cues))):
                    verb=cues[k]
                    if verb.start()>right+24:break
                    if verb.end()<=left:a,b=verb.end(),left
                    elif verb.start()>=right:a,b=right,verb.start()
                    else:
                        # A cut inside the verb is not an object boundary.
                        nearest=None
                        break
                    if b-a>(8 if cjk else 24) or re.search(r'[；;。!?！？\r\n]',part.body[a:b]):continue
                    distance=(b-a if cjk else (b-a)/4)+3*bool(re.search(r'[，,：:]',part.body[a:b]))
                    if nearest is None or distance<nearest[0]:nearest=(distance,verb)
                if not nearest:continue
                distance,verb=nearest
                label=part.body[left:right]
                phrase=''.join(t.key for t in words[i:j+1])
                if cjk and any(c in '了的着把' for c in phrase[1:-1]):continue
                # Prefer complete phrases bounded by punctuation, classifiers,
                # function words or a verb. Prevent incidental substrings.
                def edge(pos):
                    if pos<lo or pos>=hi:return 1
                    adj=words[pos]
                    space=adj.end!=left if pos<i else adj.start!=right
                    return int(space or adj.key in _EDGE or verb.start()<=adj.start<verb.end())
                boundary=edge(i-1)+edge(j+1) if cjk else 2
                prefix=part.body[max(start,left-16):left]
                before=part.body[max(start,verb.start()-16):verb.start()]
                after=part.body[verb.start():min(end,verb.end()+(4 if cjk else 24))]
                object_cue=bool(_DETERMINER.search(prefix))
                source=bool(_MOTION.search(before))
                destination=bool(_POSITION.search(after))
                value=(2*boundary+min(3,len(phrase))*.42-.4*distance
                       +1.8*object_cue+2*source+.75*destination)
                if cjk and (label[0] in '片枚张張个個只份件本' or label[-1] in '几幾那这這'):value-=1
                # The visible text always comes from the original draft.
                if end-start<=96:
                    a,b=start,end
                else:
                    a=max(start,min(left,verb.start())-18)
                    b=min(end,max(right,verb.end())+24)
                    # Keep word boundaries when a long sentence has to be clipped.
                    if not cjk:
                        while a>start and part.body[a-1].isalnum() and part.body[a].isalnum() and a>left-64:a-=1
                        while b<end and part.body[b].isalnum() and part.body[b-1].isalnum() and b<right+64:b+=1
                yield phrase,value,dict(sentence=sentence,start=a,end=b,termStart=left,termEnd=right,
                                         cue=verb[0]),label


def continuity(part,check):
    """At most two small, non-overlapping trails, preserving draft order."""
    if len(part.sentences)<3 or len(part.tokens)<36:return []
    groups={}
    for n,(term,value,mark,label) in enumerate(_mentions(part)):
        if n%256==0:check()
        if value<1.2:continue
        sentences=groups.setdefault(term,{})
        index=mark['sentence']
        if index in sentences and value<=sentences[index][0]:continue
        sentences[index]=(value,mark,label)
    candidates=[]
    for key,group in groups.items():
        if len(group)<2:continue
        values=sorted(group.values(),key=lambda v:-v[0])
        best=values[0]
        # Don't treat a repeated description or a refrain as two events.
        choices=[]
        seen=set()
        for value,mark,label in values:
            evidence=part.body[mark['start']:mark['end']]
            # Refrains may substitute a speaker while repeating the same action.
            local=max(mark['start'],mark['termStart']-6)
            pattern=(mark['cue'],part.body[local:mark['end']])
            if evidence in seen or pattern in seen:continue
            seen.add(pattern)
            seen.add(evidence)
            choices.append((value,mark))
            if len(choices)==3:break
        if len(choices)<2 or choices[1][0]<2:continue
        score=sum(v for v,_ in choices[:2])+min(4,len(group))*.5+len({m['cue'] for _,m in choices})
        marks=sorted((mark for _,mark in choices),key=lambda m:m['start'])
        if score>=10:candidates.append((score,key,best[2],marks))
    chosen=[]
    used=set()
    for score,key,label,marks in sorted(candidates,key=lambda r:-r[0]):
        if any(key in prev or prev in key for prev in used):continue
        if any(len({m['sentence'] for m in marks}&{m['sentence'] for m in row['anchors']})>=2 for row in chosen):continue
        chosen.append(dict(term=label,anchors=marks))
        used.add(key)
        if len(chosen)==2:break
    return chosen


# For narrative revisions only. A phrase in direct speech can refer to a
# different day than the narrator's "today". These offsets are prompts to
# inspect, never a proposed absolute date or a claim that the draft is wrong.
_MOMENT=re.compile(
    r'前天|昨天|昨日|昨晚|昨夜|今[晨早晚夜天日]|明[早晨晚夜天日]|后天|後天|'
    r'头天|頭天|[次翌隔][晨夜日晚天年]|[第过過]二天|当[天日晚夜年]|當[天日晚夜年]|'
    r'凌晨|清晨|天亮|破晓|破曉|正午|傍晚|黄昏|黃昏|半夜|子夜|'
    r'(?:[一二两兩三四五六七八九十百廿零〇\d]{1,5}(?:年|个月|個月|月|天|日|小时|小時|分钟|分鐘)){1,3}[以之]?([前后後])?|'
    r'(?<!\d)(?:[01]?\d|2[0-3]):[0-5]\d(?!\d)|'
    r'\b(?:yesterday|today|tonight|tomorrow|dawn|dusk|noon|midnight|'
    r'(?:next|last|that|this|following)\s+(?:morning|evening|night|day|year))\b',re.I)
_MEASURE=re.compile(
    r'(?:[零一二三四五六七八九十百千萬万两兩半]{1,7}|\d{1,7}(?:\.\d{1,6})?)\s{0,3}'
    r'(?:公里|千米|公尺|毫米|厘米|公分|米|丈|尺|寸|千克|公斤|斤|克|磅|毫升|公升|升|吨|噸|'
    r'(?:km|ft|kg|mm|cm|met(?:er|re)s?|miles?|feet|inches|pounds?)\b)',re.I)


def scene_cues(draft):
    """Small verbatim spans, ordered by the draft, never indexed or cited."""
    def positions(pattern,limit):
        spans=[]
        for match in pattern.finditer(draft):
            start,end=match.span()
            left=max(0,start-18)
            right=min(len(draft),end+18)
            # Keep dialogue boundaries and competing values visible without
            # recycling a paragraph as a fabricated "source" in a tool result.
            left=max(left,draft.rfind('\n',left,start)+1)
            br=draft.find('\n',end,right)
            if br!=-1:right=br
            if spans and spans[-1]['end']>=end:continue
            spans.append(dict(start=left,end=right,draftExcerpt=draft[left:right]))
        if len(spans)>limit:
            spans=[spans[round(i*(len(spans)-1)/(limit-1))] for i in range(limit)]
        return spans
    moments=positions(_MOMENT,5)
    measures=positions(_MEASURE,3)
    result={}
    if len(moments)>1:result['chronology']=moments
    if measures:result['measurements']=measures
    return result