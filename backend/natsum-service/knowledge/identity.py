"""Conservative web copy detection. Never rewrite the text used in citations."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import blake2b, sha256
from heapq import nsmallest
import re

from .chapter import NUMS, label_id
from .retrieval import CJK, HAN_FOLD, WORDS

# Only presentation differences are ignored. Keep word breaks, number separators,
# signs, units, case, and every substantive sentence, even in a very long article.
_WIDTH = {i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)}
_FOLD = HAN_FOLD | _WIDTH | str.maketrans({
    '“':'"', '”':'"', '‘':"'", '’':"'", '。':'.', '…':'...', '‐':'-', '‑':'-',
    '\u00ad':None, '\u200b':None, '\ufeff':None,
})
_SPACE = re.compile(r'\s+')
_CJK_SPACE = re.compile(
    rf'(?<={CJK.pattern}) (?={CJK.pattern}|[,.、:;!?"()「」『』])|'
    rf'(?<=[,.、:;!?"()「」『』]) (?={CJK.pattern})')
_LABEL = re.compile(
    r'(?:(?:原文链接|原文地址|转载自|来自|来源|责任编辑|撰文|作者|编辑|文章出处|转自|'
    r'source|originally published|byline|written by|posted by|reprinted from)\s*[:：]\s*[^。！？!?]{1,85}|'
    r'(?:分享本文|分享到|转发至|返回顶部|打印本页|复制链接|字号|share this (?:post|article)|print this page)'
    r'[\s:：»›]*)', re.I)
_PART = re.compile(
    rf'(?:第\s*[{NUMS}]+\s*[卷部篇册冊章节節回集幕话話]|'
    r'\b(?:chapter|section|part|volume|episode|act|book)\s+(?:[0-9]+|[ivxlcdm]+)\b)', re.I)
_FIGURES = re.compile(r'(?<![A-Za-z0-9])[-+]?\d+(?:[.,:/-]\d+)*(?:%|°)?')
_VOLUME = re.compile(rf'[卷册冊]\s*[{NUMS}]+')


@dataclass(frozen=True)
class Fingerprint:
    key: str
    length: int
    labels: tuple[str, ...] = ()


def passage_key(value):
    """Presentation-normalized text for copy comparison, never for quotation."""
    return _CJK_SPACE.sub('', _SPACE.sub(' ', value.translate(_FOLD)).strip())


def page_labels(title,heading):
    """A second check on indexed body matches, including pre-upgrade rows."""
    labels=[]
    for raw in (title,heading):
        text=passage_key(raw)
        if not text or text.isdecimal() and not heading:continue
        labels.extend(token.casefold().replace(' ','') for pattern in (_PART,_VOLUME)
                      for token in pattern.findall(text))
        labels.extend(_FIGURES.findall(text))
    return tuple(dict.fromkeys(labels))


class _Stream:
    """Feed consecutive text blocks without materializing the whole book again."""
    def __init__(self):
        self.hash = sha256()
        self.size = 0
        self.last = ''

    def add(self, value):
        if not value:
            return
        if self.last and not _CJK_SPACE.search(self.last+' '+value[0]):
            self.hash.update(b' ')
            self.size += 1
        self.hash.update(value.encode('utf-8'))
        self.size += len(value)
        self.last = value[-1]


def fingerprint(doc, *, cancel=None):
    """Digest actual prose plus structural labels, ignoring short publisher credits."""
    return fingerprint_parts(doc.title, ((p.heading, p.body) for p in doc.segments), cancel=cancel)


def fingerprint_parts(title, parts, *, cancel=None):
    """Also accepts a cursor over a previously indexed document, without re-fetching it."""
    full, prose, structure = _Stream(), _Stream(), _Stream()
    # Two pages of a serialized work may have the same text (e.g. a refrain).
    # A different chapter number is never evidence of a mirror.
    title = passage_key(title)
    heading = None
    initial = ''
    trailing = []
    for index, (part_heading, part_body) in enumerate(parts):
        if cancel and index % 128 == 0 and cancel():
            raise InterruptedError('已取消')
        if part_heading != heading:
            heading = part_heading
            label = passage_key(heading)
            if not index:
                initial = label
                chapter = label_id(label) or label_id(title)
                numbered = _PART.findall(label) or _PART.findall(title)
                if numbered:
                    structure.add('|'.join(x.casefold().replace(' ', '') for x in numbered))
                elif chapter and chapter[0]:
                    structure.add(str(chapter[1]))
                else:
                    # A title-less page often has just its numeric slug as title.
                    if label or not title.isdecimal():
                        structure.add('|'.join(_FIGURES.findall(label or title)))
                    if label and label not in title:
                        structure.add(label)
            else:
                structure.add(str(prose.size)+':'+label)
        for line in part_body.splitlines():
            text = passage_key(line)
            if not text:
                continue
            full.add(text)
            if not prose.size and text in (title, initial) and len(text) <= 110:
                continue
            # A credit line surrounded by paragraphs can itself be substantive.
            # Strip metadata only at the boundaries, never out of the middle.
            if len(text) <= 110 and _LABEL.fullmatch(text) and len(trailing) < 4:
                if prose.size:trailing.append(text)
                continue
            for previous in trailing:
                prose.add(previous)
            trailing.clear()
            prose.add(text)
    # Avoid matching empty shells, short metadata-only pages, or large excisions.
    body = prose if prose.size >= 64 and prose.size >= full.size * .75 else full
    identity = sha256(structure.hash.digest() + body.hash.digest()).hexdigest()
    # Keep the persisted digest stable. A shared heading such as "Chapter 3"
    # must not conceal differing volumes or dates in the page titles.
    return Fingerprint(identity, body.size, page_labels(title,initial))


def equivalent(left, right):
    return bool(left.length and left == right)


# A bounded bottom-k sample of seven-token shingles is used only to point
# out likely partial reprints to the model. Never use it to merge sources.
_SAMPLE=256


def shingles(doc):
    parts=doc.segments
    if len(parts)>24:
        parts=[parts[n*(len(parts)-1)//23] for n in range(24)]
    text=passage_key(' '.join(p.body[:1400] for p in parts)).casefold()
    if len(text)<180:return ()
    words=[]
    for part in WORDS.finditer(text):
        value=part.group()
        if CJK.match(value):words.extend(value)
        else:words.append(value)
    # Using tokens rather than whitespace makes CJK documents comparable
    # even when one publisher inserted spaces between ideographs.
    grams={blake2b('\x1f'.join(words[pos:pos+7]).encode(),digest_size=8).digest()
           for pos in range(len(words)-6)}
    return tuple(nsmallest(_SAMPLE,grams)) if len(grams)>=36 else ()


def similar(left,right):
    """Return estimated shingle Jaccard for a strong near-match, else zero."""
    if not left or not right:return 0
    # Compare a common hash range. The two lists may represent documents
    # with very different amounts of text, hence different sample cutoffs.
    a,b=set(left),set(right)
    union=nsmallest(_SAMPLE,a|b)
    shared=sum(g in a and g in b for g in union)
    return round(shared/len(union),3) if shared>=32 and shared>=.55*len(union) else 0

