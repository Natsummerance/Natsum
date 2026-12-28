"""Local, non-executing readers. Text and provenance travel together."""
from __future__ import annotations

import codecs
from dataclasses import dataclass
from html.parser import HTMLParser
import io
import json
import os
from pathlib import Path
import posixpath
import re
import subprocess
import unicodedata
from urllib.parse import unquote, urljoin, urlsplit
import xml.etree.ElementTree as ET
from zipfile import ZipFile, BadZipFile

from host_platform import node_executable
from host_process import child_environment
from .chapter import NUMS, label_id, titled_links

MAX_BYTES = 64 * 1024**2
MAX_TEXT = 16 * 1024**2
MAX_SEGMENTS = 50000
SUPPORTED = frozenset(('txt', 'md', 'markdown', 'mdx', 'rst', 'text', 'log', 'csv', 'tsv',
                       'json', 'jsonl', 'html', 'htm', 'xhtml', 'epub', 'docx', 'pdf',
                       'srt', 'vtt', 'tex', 'org', 'xml', 'odt', 'pptx'))
CHAPTER = re.compile(
    rf'^(?:第\s*[{NUMS}]+\s*[章节節集卷部篇回幕话話册冊]|卷[ {NUMS}]+|'
    r'(?:序章|序言|前言|引子|楔子|后记|尾声|终章|番外|附录)(?:$|[\s：:·0-9])|'
    r'(?:chapter|part|book|prologue|epilogue|section|act|appendix)\b)', re.I)
HEAD = re.compile(r'^(#{1,6})\s+(.+?)\s*#*$')
BREAK = re.compile(r'\n+|[。！？!?\u2026]+[”’」』\x22]?|[.](?:\s|$)')
SPACE = re.compile(r'[ \t\r\f\v\u00a0\u3000]+')
CTRL = re.compile(r'[\0-\x08\x0b\x0c\x0e-\x1f\x7f\u200b\u202a-\u202e\u2066-\u2069\ufeff]')


@dataclass(frozen=True)
class Segment:
    seq: int
    section: int
    heading: str
    page: int
    line: int
    body: str


@dataclass
class Document:
    title: str
    kind: str
    segments: list[Segment]
    links: list[tuple[str, str]]
    author: str = ''


def clean(text):
    return CTRL.sub('', unicodedata.normalize('NFC', text)).strip()


def decode(data, encoding=''):
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return data.decode('utf-32')
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode('utf-16')
    if b'\0' in data[:8192]:
        raise ValueError('此文件不是可读取的文本')
    hint = re.search(rb'(?:charset|encoding)\s*=\s*["\x27]?\s*([A-Za-z0-9_-]{2,32})',data[:2048],re.I)
    allowed = {'gbk':'gb18030','gb2312':'gb18030','big5':'big5','gb18030':'gb18030',
               'shift_jis':'shift_jis','windows-1252':'cp1252','iso-8859-1':'cp1252'}
    preferred = allowed.get((hint[1].decode() if hint else encoding).lower())
    for codec in dict.fromkeys(('utf-8-sig', preferred, 'gb18030', 'big5', 'cp1252')):
        if not codec:
            continue
        try:
            text = data.decode(codec)
            if len(CTRL.findall(text[:8192])) > 100:
                raise ValueError('文件包含过多控制字符')
            return text
        except UnicodeDecodeError:
            pass
    raise ValueError('不支持的文本编码')


class Reader(HTMLParser):
    """Visible article blocks and separately captured navigation candidates."""
    skip_tags = {'script','style','svg','canvas','template','noscript','form','iframe',
                 'button','picture','audio','video','footer','object','applet'}
    void = {'img','br','hr','wbr','input','source','meta','embed','area','link','col',
            'param','track','base'}
    breaks = {'div','p','br','li','blockquote','main','article','section','tr','pre',
              'h1','h2','h3','h4','h5','h6','dt','dd','hr','figure','table'}
    # Prefer a publisher's specific reading region to a surrounding <main>
    # that also contains menus, language switches, licenses and category bars.
    reading = {'mw-parser-output','readcontent','chaptercontent','chapter-content','article-body'}
    navigation = {'mw-editsection','mw-cite-backlink','licensecontainer','navbox',
                  'printfooter','catlinks','pagination','chapter-nav','post-navigation'}
    page_link = re.compile(
        r'(?:回到?|返回|打開|打开)?(?:目[录錄]|章[节節]目[录錄]|[上下前后後]一?[回章页頁節节]|书架|書架|'
        r'(?:next|previous)(?:\s+(?:page|chapter))?|(?:table of )?contents|index)',re.I)

    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.base = url
        self.track = []
        self.text, self.main, self.links, self.title = [], [], [], []
        self.skip = self.article = self.nav = self.reading_depth = 0
        self.prose = []
        self.wikisource = (urlsplit(url).hostname or '').lower().endswith('.wikisource.org')
        self.anchor = None
        self.head = False

    def write(self, s):
        if not self.skip and not self.head and not self.nav:
            self.text.append(s)
            if self.article:
                self.main.append(s)
            if self.reading_depth:
                self.prose.append(s)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        visible = tag not in self.skip_tags and 'hidden' not in a and a.get('aria-hidden') != 'true'
        visible = visible and not re.search(r'display\s*:\s*none|visibility\s*:\s*hidden',a.get('style') or '',re.I)
        if tag in self.void:
            if visible and tag in self.breaks:
                self.write('\n')
            return
        if len(self.track)>384:
            raise ValueError('网页结构过深')
        article = tag in ('article','main') or a.get('role')=='main' or (
            tag in ('div','section') and re.search(
                r'(?:^|[\s_-])(?:chaptercontent|chapter-content|readcontent|mw-parser-output|正文|article-body|content)(?:$|[\s_-])',
                (a.get('id') or '')+' '+(a.get('class') or ''),re.I) is not None)
        names=set(((a.get('id') or '')+' '+(a.get('class') or '')).casefold().split())
        reading=bool(names & self.reading) or 'articlebody' in (a.get('itemprop') or '').casefold().split()
        nav = (tag in ('nav','aside') or a.get('role')=='navigation' or bool(names & self.navigation)
               or self.wikisource and (tag=='ol' and 'references' in names or tag=='sup' and 'reference' in names))
        self.track.append((tag,not visible,article,nav,reading))
        self.reading_depth+=reading
        self.skip += not visible
        self.article += article
        self.nav += nav
        if tag=='title':
            self.head=True
        if self.skip:
            return
        if tag in self.breaks:
            self.write('\n'+('#'*int(tag[1])+' ' if re.fullmatch('h[1-6]',tag) else ''))
        if tag=='a' and a.get('href'):
            self.anchor=(a['href'],[])

    def handle_endtag(self, tag):
        if tag in self.void:
            return
        for n in reversed(range(len(self.track))):
            if self.track[n][0]==tag:
                break
        else:
            return
        while len(self.track)>n:
            name,skip,article,nav,reading=self.track.pop()
            if name=='a' and self.anchor:
                href,parts=self.anchor
                text=SPACE.sub(' ',''.join(parts)).strip()
                if text and not href.startswith('#') and len(self.links)<20000 and len(href)<=4096:
                    try:
                        self.links.append((text[:200],urljoin(self.base,href)))
                    except ValueError:
                        pass
                self.anchor=None
            if name=='title':
                self.head=False
            if name in self.breaks:
                self.write('\n')
            if name in ('td','th'):
                self.write('\t')
            self.skip-=skip
            self.article-=article
            self.nav-=nav
            self.reading_depth-=reading

    def handle_data(self, data):
        if self.skip:
            return
        if self.head:
            self.title.append(data)
        elif self.anchor:
            self.anchor[1].append(data)
        self.write(data)

    def body(self):
        # Drop lines made entirely of actual pager links. The links themselves
        # remain discoverable for chapter selection. Keep prose and dialogue
        # containing the same words, even if there is a matching link nearby.
        prose=''.join(self.prose).strip()
        main=''.join(self.main).strip()
        body=prose if prose else main if len(main)>=32 else ''.join(self.text).strip()
        labels={label for label,_ in self.links if self.page_link.fullmatch(label)}
        if not labels:return body
        pager=re.compile('|'.join(map(re.escape,sorted(labels,key=len,reverse=True))))
        def controls(line):
            if not line.strip() or len(line)>160 or not pager.search(line):return False
            return not pager.sub('',line).strip(' \t\r\u00a0\u3000<>-—|·‹›«»←→【】[]/')
        return '\n'.join(line for line in body.splitlines() if not controls(line))


def html_page(data,url='',encoding=''):
    reader=Reader(url)
    reader.feed(decode(data,encoding))
    reader.close()
    return clean(''.join(reader.title))[:220],reader.body(),reader.links


def _xml(data):
    if re.search(rb'<!\s*(?:DOCTYPE|ENTITY)',data.replace(b'\0',b''),re.I):
        raise ValueError('不解析带实体声明的文档')
    return ET.fromstring(data)


def package(data,kind):
    with ZipFile(io.BytesIO(data)) as archive:
        info=archive.infolist()
        if len(info)>15000 or sum(x.file_size for x in info)>256*1024**2:
            raise ValueError('文档展开后过大')
        def load(name):
            if name not in archive.NameToInfo or name.startswith(('/', '../')) or '\\' in name:
                raise ValueError('文档内部引用无效')
            entry=archive.getinfo(name)
            if entry.file_size>40*1024**2 or entry.flag_bits & 1:
                raise ValueError('文档已加密或章节过大')
            return archive.read(entry)
        if kind=='epub':
            manifest=_xml(load('META-INF/container.xml')).find('.//{*}rootfile')
            if manifest is None:
                raise ValueError('EPUB 缺少目录')
            root=manifest.attrib['full-path']
            book=_xml(load(root))
            items={r.get('id'):r.get('href') for r in book.findall('.//{*}manifest/{*}item')
                   if r.get('href') and r.get('media-type') in ('application/xhtml+xml','text/html')}
            # 以 OPF spine 为准。ZIP 内部文件名和实际章节顺序经常不同。
            seen=set()
            size=0
            for item in book.findall('.//{*}spine/{*}itemref'):
                ref=items.get(item.get('idref'))
                if not ref:
                    continue
                name=posixpath.normpath(posixpath.join(posixpath.dirname(root),unquote(urlsplit(ref).path)))
                if name in seen:
                    continue
                seen.add(name)
                title,body,_=html_page(load(name))
                size+=len(body)
                if size>MAX_TEXT: raise ValueError('电子书正文过长')
                if body:
                    yield title,body,0
            return
        if kind=='pptx':
            names=sorted((x.filename for x in info if re.fullmatch(r'ppt/slides/slide\d+\.xml',x.filename)),
                         key=lambda x:int(re.search(r'\d+',x)[0]))
        else:
            names=['word/document.xml' if kind=='docx' else 'content.xml']
        for number,name in enumerate(names,1):
            page=_xml(load(name))
            rows=[]
            for paragraph in page.iter():
                role=paragraph.tag.split('}')[-1]
                if role not in ('p','h'):
                    continue
                if kind=='odt':
                    value=''.join(paragraph.itertext())
                else:
                    value=''.join(n.text or '' if n.tag.endswith('}t') else '\n' if n.tag.endswith('}br') else
                                  '\t' if n.tag.endswith('}tab') else '' for n in paragraph.iter())
                style=paragraph.find('.//{*}pStyle')
                if role=='h' or style is not None and any(
                        re.match(r'(?:Heading|标题|Title)',v,re.I) for v in style.attrib.values()):
                    value='# '+value
                if value.strip():
                    rows.append(value)
            if rows:
                yield '', '\n'.join(rows), number if kind=='pptx' else 0


def pdf(data):
    runner=Path(__file__).with_name('pdf.mjs')
    try:
        result=subprocess.run([node_executable(),'--max-old-space-size=512',str(runner)],input=data,
                              stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=120,
                              cwd=runner.parent, creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0),
                              env=child_environment({k:os.environ[k] for k in
                                  ('PATH','SYSTEMROOT','WINDIR','TMP','TEMP','TMPDIR','LANG')
                                  if k in os.environ}))
        if result.returncode==0:
            pages=json.loads(result.stdout)
            for number,text in pages:
                yield '',text,number
            return
    except (OSError,ValueError,subprocess.TimeoutExpired):
        pass
    raise ValueError('无法提取 PDF 正文，请检查密码、文字层或页数')


def sections(blocks):
    """Split at real boundaries. Store non-overlapping originals for stable citations."""
    section=0
    heading=''
    line_number=0
    seq=0
    total=0
    for label,content,page in blocks:
        total+=len(content)
        if total>MAX_TEXT:raise ValueError('文档正文过长，请分卷导入')
        if label or not page:
            heading=label[:180]
            section+=1
        buffer=''
        start=line_number+1
        for raw in content.splitlines()+['']:
            line_number+=1
            line=clean(SPACE.sub(' ',raw))
            match=HEAD.fullmatch(line) if len(line)<=220 else None
            chapter=match[2] if match else (line if len(line)<=110 and CHAPTER.match(line)
                                             and not re.search(r'[。！？!?]',line) else '')
            if chapter:
                if buffer:
                    yield Segment(seq,section,heading,page,start,buffer)
                    seq+=1
                    buffer=''
                if (heading and heading!=chapter) or (seq and not heading):section+=1
                heading=chapter[:180]
                continue
            if not line:continue
            if not buffer:start=line_number
            buffer+=('\n' if buffer else '')+line
            offset=0
            while len(buffer)-offset>800:
                # Long, punctuation-free lines are common in web fiction.
                window=buffer[offset:offset+800]
                position=max((m.end() for m in BREAK.finditer(window) if m.end()>=390),default=0)
                if not position:
                    gap=window.rfind(' ',390,800)
                    position=gap+1 if gap>=390 else 760
                yield Segment(seq,section,heading,page,start,window[:position].strip())
                seq+=1
                start+=window[:position].count('\n')
                offset+=position
                if seq>MAX_SEGMENTS:raise ValueError('文档段落过多')
            buffer=buffer[offset:].lstrip()
        if buffer:
            yield Segment(seq,section,heading,page,start,buffer)
            seq+=1
        if seq>MAX_SEGMENTS:raise ValueError('文档段落过多')


def parse(data,name,*,url='',kind=None,encoding='',title=''):
    if not data or len(data)>MAX_BYTES:
        raise ValueError('文件为空或超过 64 MiB')
    ext=Path(name).suffix.lower().lstrip('.')
    if data[:5]==b'%PDF-': kind='pdf'
    kind=kind or ext or 'txt'
    if kind not in SUPPORTED:
        raise ValueError('暂不支持此文件格式')
    links=[]
    try:
        if kind in ('epub','docx','pptx','odt'):
            blocks=package(data,kind)
        elif kind=='pdf':
            blocks=pdf(data)
        elif kind in ('html','htm','xhtml'):
            label,body,links=html_page(data,url,encoding)
            if url and links:
                links=titled_links(links,body)
            title=title or label
            blocks=[('',body,0)]
        else:
            body=decode(data,encoding)
            if kind=='json':
                try:body=json.dumps(json.loads(body),ensure_ascii=False,indent=2)
                except (ValueError,RecursionError):pass
            blocks=[('',body,0)]
        parts=list(sections(blocks))
    except (BadZipFile,ET.ParseError,KeyError,RuntimeError,NotImplementedError,RecursionError) as exc:
        raise ValueError('文档结构无效、加密或格式不受支持') from exc
    # A page consisting solely of linked chapter headings has no prose.
    # Preserve it for directory navigation, never invent a body to index.
    if not parts and not (url and any(label_id(label) for label,_ in links)):
        raise ValueError('未发现可检索的正文' + ('，扫描件需要文字层' if kind=='pdf' else ''))
    return Document(clean(title or Path(name).stem or '未命名')[:200],kind,parts,links)
