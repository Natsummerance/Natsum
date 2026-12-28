"""Interpret chapter labels, never their DOM positions."""
from __future__ import annotations

import re
import unicodedata

NUMS='〇零○一二三四五六七八九十百千万萬两兩壹贰貳叁參肆伍陆陸柒捌玖拾佰仟廿卅0-9０-９'
DIGITS=str.maketrans('〇零○一二三四五六七八九两兩壹贰貳叁參肆伍陆陸柒捌玖拾佰仟萬',
                    '00012345678922122334566789十百千万')
UNITS={'十':10,'百':100,'千':1000,'万':10000}
ROMAN=re.compile(r'm{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3})$')
LETTERS=dict(i=1,v=5,x=10,l=50,c=100,d=500,m=1000)
WORDS='zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen'.split()
ENGLISH={w:i for i,w in enumerate(WORDS)}
for i,ten in enumerate('twenty thirty forty fifty sixty seventy eighty ninety'.split(),2):
    ENGLISH[ten]=10*i
    for j,w in enumerate(WORDS[1:10],1):
        ENGLISH[ten+' '+w]=10*i+j

CN=re.compile(rf'^(?:(?:第\s*)?[{NUMS}]+\s*[卷部篇册冊][\s·:、-]*)?第\s*([{NUMS}]+)\s*[章节節集回幕话話]')
EN=re.compile(r'^(?:chapter|chap\.?|section|act|episode)\s+(\d{1,6}|[a-z]+(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?)\b')
BARE=re.compile(rf'^([{NUMS}]+|[ivxlcdm]{{1,15}})(?:$|[.、:]\s*)')
DECORATION=re.compile(r'^(?:\s*[【〔\[(〈《·]\s*)+')

def number(raw):
    raw=raw.translate(DIGITS).replace('廿','二十').replace('卅','三十').translate(DIGITS)
    if raw.isascii() and raw.isdigit():return int(raw) if len(raw)<=6 else None
    if raw and ROMAN.fullmatch(raw):
        values=[LETTERS[c] for c in raw]+[0]
        return sum(a if a>=b else -a for a,b in zip(values,values[1:]))
    if raw.replace('-',' ') in ENGLISH:return ENGLISH[raw.replace('-',' ')]
    # 〇一二、十二、一百零二、壹佰貳拾均按章号解读。
    total,pending,previous=0,'',100000
    for char in raw:
        if char.isdigit():pending+=char;continue
        unit=UNITS.get(char)
        if not unit or unit>=previous or len(pending)>4:return None
        total+=int(pending or 1)*unit
        pending,previous='',unit
    if len(pending)>5:return None
    return total+int(pending or 0) if total else None


def label_id(label):
    text=unicodedata.normalize('NFKC',label.strip()).casefold()
    text=DECORATION.sub('',text)
    for explicit,pattern in ((True,CN),(True,EN),(False,BARE)):
        m=pattern.match(text)
        if m:
            key=number(m[1])
            if key and key<=99999:return explicit,key
    return None
