"""Bounded UTF-8 readers for local corpora. Never evaluate metadata or follow links."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import json
import re

from .chapter import label_id
from .documents import BREAK, CHAPTER, HEAD, SPACE, _COUPLET, _CROSS_REFERENCE, _NUMBER_LINE, clean

JSON_RECORD_BYTES=4*1024**2
TEXT_BLOCK=65536


@dataclass(frozen=True, slots=True)
class Passage:
    section: int
    heading: str
    chapter: int | None
    line: int
    body: str
    metadata: str = ''
    leading: str | None = None


def _chapter(label):
    value=label_id(label)
    if value and value[0]:return value[1]
    # Directory recognition intentionally caps web chapter numbers. Local
    # combined editions can contain more than 99,999 numbered chapters.
    large=re.match(r'^(?:第\s*(\d{6,9})\s*[章节節集回幕话話]|(?:chapter|section)\s+(\d{6,9})\b)',label,re.I)
    return int(large[1] or large[2]) if large else None


def _parts(text):
    """Yield complete non-overlapping passages and leave the short tail to the caller."""
    offset=0
    while len(text)-offset>800:
        window=text[offset:offset+800]
        cut=max((m.end() for m in BREAK.finditer(window) if m.end()>=390),default=0)
        if not cut:
            gap=window.rfind(' ',390)
            cut=gap+1 if gap>=390 else 760
        yield window[:cut]
        offset+=cut


def _cut(piece,tail):
    """Retain the actual separator at a split. None denotes a new section."""
    body=piece.strip()
    if not body:
        return '',None,tail+piece if tail is not None and len(tail)+len(piece)<=4096 else None
    leading=None if tail is None else tail+piece[:len(piece)-len(piece.lstrip())]
    return body,leading,piece[len(piece.rstrip()):]


def _plain(stream,title,check):
    heading=''
    chapter=_chapter(title)
    section=line=start=0
    label_line=0
    new_section=True
    tail=None
    buffer=''
    lines=deque()
    continued=False
    while raw:=stream.readline(TEXT_BLOCK):
        check()
        if '\0' in raw:raise ValueError('语料包含二进制内容，请使用 UTF-8 纯文本')
        if not continued:line+=1
        continuation=continued
        continued=not raw.endswith('\n')
        collapsed=SPACE.sub(' ',raw)
        part=clean(collapsed)
        if not part:continue
        if not continuation and (not continued or len(raw)<TEXT_BLOCK):
            if new_section and line-label_line<=8 and _NUMBER_LINE.fullmatch(heading):
                if re.fullmatch(r'[-_=]{10,}',part):continue
                if _COUPLET.fullmatch(part):
                    heading+=' '+part
                    continue
            match=HEAD.fullmatch(part) if len(part)<=220 else None
            label=match[2] if match else (part if len(part)<=110 and CHAPTER.match(part)
                                           and not re.search(r'[。．！？!?]',part)
                                           and not _CROSS_REFERENCE.match(part) else '')
            if label:
                body,leading,_=_cut(buffer,tail)
                if body:yield Passage(section,heading,chapter,start,body,leading=leading)
                buffer=''
                tail=None
                lines.clear()
                new_section=True
                heading=label[:180]
                label_line=line
                chapter=_chapter(heading) or chapter
                continue
        if new_section:
            section+=1
            new_section=False
        if not buffer:start=line
        gap='' if not buffer or continuation else '\n'
        if continuation and collapsed.startswith(' ') and not buffer.endswith(' '):gap=' '
        if gap=='\n':lines.append(line)
        buffer+=gap+part+(' ' if continued and collapsed.endswith(' ') else '')
        offset=0
        for piece in _parts(buffer):
            body,leading,tail=_cut(piece,tail)
            if body:yield Passage(section,heading,chapter,start,body,leading=leading)
            for _ in range(piece.count('\n')):start=lines.popleft()
            offset+=len(piece)
        buffer=buffer[offset:]
    body,leading,_=_cut(buffer,tail)
    if body:yield Passage(section,heading,chapter,start,body,leading=leading)


def _record(raw,line):
    try:
        item=json.loads(raw.decode('utf-8-sig' if line==1 else 'utf-8'))
        if isinstance(item,str):item={'text':item}
        if not isinstance(item,dict):raise ValueError()
        text=next((item.get(k) for k in ('text','content','body','document')
                   if isinstance(item.get(k),str) and item[k].strip()),None)
        if not text or '\0' in text:raise ValueError()
        # Preserve references as inert labels. Unknown fields and arbitrarily
        # large nested object trees are never forwarded to a model.
        meta={key:clean(str(item[key]))[:cap] for key,cap in (
            ('id',160),('title',180),('author',120),('url',1024),('source',256))
            if type(item.get(key)) in (str,int)}
        raw_chapter=item.get('chapter')
        heading=clean(str(item.get('heading') or meta.get('title') or
                          (raw_chapter if isinstance(raw_chapter,str) else '')))[:180]
        if type(raw_chapter)==int and 0<=raw_chapter<=2**31-1:chapter=raw_chapter
        elif isinstance(raw_chapter,str) and raw_chapter.isdecimal() and len(raw_chapter)<=9:
            chapter=int(raw_chapter)
        else:chapter=_chapter(raw_chapter[:180]) if isinstance(raw_chapter,str) else None
        if chapter is None:chapter=_chapter(heading)
        metadata=json.dumps(meta,ensure_ascii=False,separators=(',',':')) if meta else ''
        # json.loads accepts unpaired surrogates, but SQLite text does not.
        (metadata+heading).encode()
        text.encode()
        return heading,chapter,metadata,text
    except (UnicodeError,ValueError,RecursionError) as exc:
        raise ValueError(f'JSONL 第 {line} 行无效，须为 UTF-8 字符串或含 text、content、body、document 的记录') from exc


def _jsonlines(stream,check):
    section=line=0
    while raw:=stream.readline(JSON_RECORD_BYTES+1):
        check()
        line+=1
        if len(raw)>JSON_RECORD_BYTES:raise ValueError(f'JSONL 第 {line} 行超过 4 MiB，请拆分单条记录')
        if not raw.strip():continue
        heading,chapter,metadata,value=_record(raw,line)
        text=clean(SPACE.sub(' ',value.replace('\r\n','\n').replace('\r','\n')))
        if not text:raise ValueError(f'JSONL 第 {line} 行没有正文')
        section+=1
        offset=0
        tail=None
        for piece in _parts(text):
            body,leading,tail=_cut(piece,tail)
            if body:yield Passage(section,heading,chapter,line,body,metadata,leading)
            offset+=len(piece)
        body,leading,_=_cut(text[offset:],tail)
        if body:yield Passage(section,heading,chapter,line,body,metadata,leading)


def passages(path,kind,title,check,progress):
    records=kind in ('jsonl','ndjson')
    options={} if records else {'encoding':'utf-8-sig'}
    try:
        with path.open('rb' if records else 'r',**options) as stream:
            source=_jsonlines(stream,check) if records else _plain(stream,title,check)
            position=0
            for i,part in enumerate(source):
                if i%64==0:
                    check()
                    if progress:
                        read=(stream if records else stream.buffer).tell()
                        if read-position>=1024**2:
                            position=read
                            progress(read)
                yield part
    except UnicodeDecodeError as exc:
        raise ValueError('大型语料须使用 UTF-8 编码') from exc
