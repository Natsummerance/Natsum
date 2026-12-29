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
                       'json', 'jsonl', 'ndjson', 'html', 'htm', 'xhtml', 'epub', 'docx', 'pdf',
                       'srt', 'vtt', 'tex', 'org', 'xml', 'odt', 'pptx'))
CHAPTER = re.compile(
    rf'^(?:第\s*[{NUMS}]+\s*[章节節集卷部篇回幕话話册冊]|卷[ {NUMS}]+|'
    r'(?:序章|序言|前言|引子|楔子|后记|尾声|终章|番外|附录)(?:$|[\s：:·0-9])|'
    r'(?:chapter|part|book|prologue|epilogue|section|act|appendix)\b)', re.I)
HEAD = re.compile(r'^(#{1,6})\s+(.+?)\s*#*$')
BREAK = re.compile(r'\n+|[。．！？!?\u2026]+[”’」』\x22]?|[.](?:\s|$)')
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
    chapter: int | None = None


@dataclass
class Document:
    title: str
    kind: str
    segments: list[Segment]
    links: list[tuple[str, str]]
    author: str = ''
    # Only anchors in the chosen reading region count towards link density.
    # Keep links from menus, references and pagers in links for discovery.
    body_links: list[tuple[str, str]] | None = None


def clean(text):
    return CTRL.sub('', unicodedata.normalize('NFC', text)).strip()


_CODECS={'utf8':'utf-8-sig','utf-8':'utf-8-sig','gb2312':'gb18030','gbk':'gb18030',
         'gb18030':'gb18030','big5':'big5','shift_jis':'shift_jis',
         'windows-1252':'cp1252','iso-8859-1':'cp1252'}


def _declared_html_codecs(data,encoding):
    meta=re.search(rb'<meta\b[^>]{0,400}?\bcharset\s*=\s*["\x27]?\s*([A-Za-z0-9_-]{2,32})',data[:4096],re.I)
    names=(meta[1].decode().lower() if meta else '',(encoding or '').lower())
    return tuple(dict.fromkeys(_CODECS[name] for name in names if name in _CODECS))


def html_codecs(data, encoding=''):
    """Declared web charsets eligible for bounded recovery in web.page_document."""
    return tuple(codec for codec in _declared_html_codecs(data,encoding)
                 if codec in ('utf-8-sig','gb18030','big5'))


def decode(data, encoding='',*,remote_html=False):
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return data.decode('utf-32')
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode('utf-16')
    if b'\0' in data[:8192]:
        raise ValueError('此文件不是可读取的文本')
    hint = re.search(rb'(?:charset|encoding)\s*=\s*["\x27]?\s*([A-Za-z0-9_-]{2,32})',data[:2048],re.I)
    preferred = _CODECS.get((hint[1].decode() if hint else encoding or '').lower())
    # One broken byte in a declared UTF-8 article can make a strict cp1252
    # fallback succeed with garbled text. Let the web reader inspect damage
    # using the declared codecs. Unlabelled and local files remain unchanged.
    declared=_declared_html_codecs(data,encoding) if remote_html else ()
    candidates=declared[:1] if declared else (preferred,'gb18030','big5','cp1252')
    for codec in dict.fromkeys(('utf-8-sig', *candidates)):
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


BLOCKED=re.compile(r'^(?:(?:请先|立即|需要|账号)?登录(?:后|验证|会员)|验证码|安全验证|访问受限|just a moment|log in to|sign in to|captcha|access denied|verify you are human|robot check)',re.I)
REQUIRES_ACCESS=re.compile(r'(登录后阅读|付费后继续|订阅后查看|购买本章|本章为VIP|captcha-delivery|cf-chl-)',re.I)


def blocked_notice(text):
    return BLOCKED.search(text) or REQUIRES_ACCESS.search(text)


class _ReadingSpan:
    """Find dominant prose surrounded by link-heavy menus in unlabelled HTML.

    Use prefix counts and slices into the original fragment and link lists.
    A page can have many nested containers. Never build a DOM or duplicate
    its paragraphs for each ancestor.
    """
    blocks={'div','main','section','td'}

    def __init__(self):
        # Visible, linked and substantive unlinked characters.
        self.total=[0,0,0]
        self.main=[0,0,0]
        self.opened={}
        self.discussions=set()
        self.discussion_chars=0
        self.best=[None,None]

    def text(self,s,anchor,main):
        n=len(s.strip())
        if not n:return
        linked=n if anchor else 0
        prose=n if not anchor and n>=22 else 0
        if main and self.discussions:self.discussion_chars+=prose
        for counts in (self.total,self.main) if main else (self.total,):
            counts[0]+=n
            counts[1]+=linked
            counts[2]+=prose

    def start(self,reader):
        self.opened[len(reader.track)]=(*self.total,len(reader.text),len(reader.links),bool(reader.article))

    def finish(self,reader):
        start=self.opened.pop(len(reader.track)+1,None)
        if not start:return
        before,linked,long_text,i,j,in_main=start
        chars,links,prose=(self.total[0]-before,self.total[1]-linked,self.total[2]-long_text)
        if prose<320 or links*5>chars:return
        score=prose+.12*(chars-links)-links
        for region in (0,1) if in_main else (0,):
            current=self.best[region]
            if not current or score>current[0]:
                self.best[region]=(score,prose,links,chars,i,len(reader.text),j,len(reader.links))

    def teaser(self,region,length):
        if region==1:
            return self.main[2]<420 and self.total[2]>=max(1400,6*self.main[2])
        if region>=2:
            return self.main[2]-self.discussion_chars>=max(1200,3*length)
        return False

    def select(self,region):
        if region>1 or not self.best[region]:return None
        _,prose,links,size,*span=self.best[region]
        chars,linked,total=(self.total,self.main)[region]
        # Preserve multi-section pages, product lists and link directories.
        if total<960 or prose<chars*.32 or total-prose>max(180,total*.04):return None
        if chars-linked-(size-links)>max(320,min(640,prose*.18)):return None
        if linked-links>=max(48,linked*.45):return span
        return None


class Reader(HTMLParser):
    """Visible article blocks and separately captured navigation candidates."""
    skip_tags = {'script','style','svg','canvas','template','noscript','form','iframe',
                 'button','picture','audio','video','object','applet'}
    void = {'img','br','hr','wbr','input','source','meta','embed','area','link','col',
            'param','track','base'}
    breaks = {'div','p','br','li','blockquote','main','article','section','tr','pre',
              'h1','h2','h3','h4','h5','h6','dt','dd','hr','figure','table'}
    paragraphs = {'p','blockquote','pre'}
    # Prefer a publisher's specific reading region to a surrounding <main>
    # that also contains menus, language switches, licenses and category bars.
    reading = {'mw-parser-output','readcontent','chaptercontent','chapter-content','article-body',
               'contentmain','articlecontent',
               'article__body','article-content','entry-content','post-content','story-body',
               'post-body','entry-body','field--name-body','field-name-body'}
    title_tags = ('citation_title','og:title','twitter:title')
    navigation = {'mw-editsection','mw-cite-backlink','licensecontainer','navbox',
                  'printfooter','catlinks','pagination','chapter-nav','post-navigation',
                  'site-header','site-footer','sidebar','breadcrumb','breadcrumbs','site-navigation',
                  'entry-share','share-buttons','related-posts','article-related','screen-reader-text',
                  'sr-only','cookie-notice','cookie-banner','onetrust-consent-sdk'}
    page_link = re.compile(
        r'(?:回到?|返回|打開|打开)?(?:目[录錄]|章[节節]目[录錄]|[上下前后後]一?[回章页頁節节]|书架|書架|'
        r'(?:next|previous)(?:\s+(?:page|chapter))?|(?:table of )?contents|index)',re.I)

    def __init__(self, url):
        super().__init__(convert_charrefs=True)
        self.base = url
        self.track = []
        self.text, self.main, self.links, self.title = [], [], [], []
        self.skip = self.article = self.nav = self.reading_depth = self.article_depth = 0
        self.main_depth = self.paragraph_depth = self.main_chars = 0
        self.prose, self.articles = [], []
        self.metadata = {}
        self.link_regions = []
        self.body_links = []
        self.wiki = (urlsplit(url).hostname or '').lower().endswith(
            ('.wikisource.org','.wikipedia.org','.wikibooks.org','.wikiversity.org','.wikiquote.org'))
        self.anchor = None
        self.head = False
        self.has_title = False
        self.specific=False
        self.spans=_ReadingSpan() if url and not self.wiki else None

    def write(self, s):
        if not self.skip and not self.head and not self.nav:
            self.text.append(s)
            if self.article:
                self.main.append(s)
                if (self.main_depth and self.track and not self.anchor and not self.reading_depth and
                        (self.paragraph_depth or self.track[-1][0] in ('article','main'))):
                    self.main_chars+=len(s.strip())
            if self.article_depth:
                self.articles.append(s)
            if self.reading_depth:
                self.prose.append(s)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        visible = tag not in self.skip_tags and 'hidden' not in a and a.get('aria-hidden') != 'true'
        visible = visible and not re.search(r'display\s*:\s*none|visibility\s*:\s*hidden',a.get('style') or '',re.I)
        if tag in self.void:
            if visible and tag in self.breaks:
                self.write('\n')
            if visible and not self.skip and tag=='meta':
                key=(a.get('property') or a.get('name') or '').strip().casefold()
                if key in self.title_tags:
                    value=clean((a.get('content') or '')[:220])
                    if value:self.metadata.setdefault(key,value)
            return
        if len(self.track)>384:
            raise ValueError('网页结构过深')
        main = tag in ('article','main') or a.get('role')=='main'
        article = main or (
            tag in ('div','section') and re.search(
                r'(?:^|[\s_-])(?:chaptercontent|chapter-content|readcontent|mw-parser-output|正文|article-body|content)(?:$|[\s_-])',
                (a.get('id') or '')+' '+(a.get('class') or ''),re.I) is not None)
        names=set(((a.get('id') or '')+' '+(a.get('class') or '')).casefold().split())
        reading=bool(names & self.reading) or 'articlebody' in (a.get('itemprop') or '').casefold().split()
        nav = (tag in ('nav','aside','footer') or a.get('role') in ('navigation','banner','menu','contentinfo')
               or bool(names & self.navigation)
               or self.wiki and bool(names & {'references','reference','reflist','mw-references-wrap',
                                                'mw-ref','hatnote','noprint'}))
        self.track.append((tag,not visible,article,nav,reading,main))
        self.reading_depth+=reading
        self.skip += not visible
        self.article += article
        self.main_depth += main
        self.article_depth += tag=='article'
        self.paragraph_depth += tag in self.paragraphs
        self.nav += nav
        if tag=='title':
            self.head=True
        if self.skip:
            return
        if self.spans and reading and not self.nav and (names & {'mw-parser-output','readcontent','chaptercontent','chapter-content'}
                or 'articlebody' in (a.get('itemprop') or '').casefold().split()):
            self.specific=True
        if self.spans and not self.nav:
            if names & {'comment','comments','entry-comments','comment-list','comment-content','comments-area'}:
                self.spans.discussions.add(len(self.track))
            if tag in self.spans.blocks:self.spans.start(self)
        if tag in self.breaks:
            self.write('\n'+('#'*int(tag[1])+' ' if re.fullmatch('h[1-6]',tag) else ''))
        if tag=='a' and a.get('href'):
            regions = () if self.nav else (True,self.article,self.article_depth,self.reading_depth)
            self.anchor=(a['href'],[],regions)

    def handle_endtag(self, tag):
        if tag in self.void:
            return
        for n in reversed(range(len(self.track))):
            if self.track[n][0]==tag:
                break
        else:
            return
        while len(self.track)>n:
            name,skip,article,nav,reading,main=self.track.pop()
            if name=='a' and self.anchor:
                href,parts,regions=self.anchor
                text=SPACE.sub(' ',''.join(parts)).strip()
                if text and not href.startswith('#') and len(self.links)<20000 and len(href)<=4096:
                    try:
                        self.links.append((text[:200],urljoin(self.base,href)))
                        self.link_regions.append(regions)
                    except ValueError:
                        pass
                self.anchor=None
            if name=='title':
                self.head=False
                if not self.has_title:self.has_title=bool(''.join(self.title).strip())
            if name in self.breaks:
                self.write('\n')
            if name in ('td','th'):
                self.write('\t')
            if self.spans:
                self.spans.discussions.discard(len(self.track)+1)
                if name in self.spans.blocks:self.spans.finish(self)
            self.skip-=skip
            self.article-=article
            self.main_depth-=main
            self.article_depth-=name=='article'
            self.paragraph_depth-=name in self.paragraphs
            self.nav-=nav
            self.reading_depth-=reading

    def handle_data(self, data):
        if self.skip:
            return
        if self.head:
            if not self.has_title:self.title.append(data)
        elif self.anchor:
            self.anchor[1].append(data)
        if self.spans and not self.head and not self.nav:
            self.spans.text(data,self.anchor,self.article)
        self.write(data)

    def body(self):
        # Drop lines made entirely of actual pager links. The links themselves
        # remain discoverable for chapter selection. Keep prose and dialogue
        # containing the same words, even if there is a matching link nearby.
        notice=False
        for region, fragments in ((3,self.prose),(2,self.articles),(1,self.main),(0,self.text)):
            body=''.join(fragments).strip()
            # A teaser card can be the only <article> or post-content node
            # inside a long article. Require substantial paragraph text in
            # the enclosing main region, not a menu or a list of links.
            # Trimming a menu or widening a teaser must never suppress a
            # notice checked by the public fetcher.
            if self.spans and blocked_notice(body[:200]):
                notice=True
                break
            if region==3 and body and self.specific:break
            if self.spans and body and self.spans.teaser(region,len(body)):continue
            if region>=2 and len(body)<65 and self.main_chars>=max(65,3*len(body)):
                continue
            if region==0 or body and (region==3 or len(body)>=32):
                break
        labels={label for label,_ in self.links if self.page_link.fullmatch(label)}
        first,last=0,len(self.links)
        if self.spans and not notice and (span:=self.spans.select(region)):
            i,j,first,last=span
            body=''.join(self.text[i:j]).strip()
        self.body_links=[self.links[i] for i in range(first,last)
                         if self.link_regions[i] and self.link_regions[i][region] and self.links[i][0] not in labels]
        if not labels:return body
        pager=re.compile('|'.join(map(re.escape,sorted(labels,key=len,reverse=True))))
        def controls(line):
            if not line.strip() or len(line)>160 or not pager.search(line):return False
            return not pager.sub('',line).strip(' \t\r\u00a0\u3000<>-—|·‹›«»←→【】[]/')
        return '\n'.join(line for line in body.splitlines() if not controls(line))


def _html_page(data,url,encoding):
    reader=Reader(url)
    source=decode(data,encoding,remote_html=bool(url))
    reader.feed(source)
    reader.close()
    body=reader.body()
    # Some forums serve the complete static thread only to non-JS clients.
    # Use that public rendering only if the ordinary body was entirely empty.
    if url and not body and re.search(r'<noscript\b',source,re.I):
        fallback=Reader(url)
        fallback.skip_tags=fallback.skip_tags-{'noscript'}
        fallback.feed(source)
        fallback.close()
        rendered=fallback.body()
        if len(rendered.strip())>=120:
            reader,body=fallback,rendered
    title=SPACE.sub(' ',clean(''.join(reader.title)))[:220]
    if not title:
        title=next((reader.metadata[key] for key in reader.title_tags if key in reader.metadata),'')
    if not title and (heading:=re.search(r'(?m)^#[ \t]+([^\r\n]{1,220})',body)):
        title=clean(heading[1])
    return ' '.join(title.split()),body,reader.links,reader.body_links


def html_page(data,url='',encoding=''):
    return _html_page(data,url,encoding)[:3]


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


# The source file stays byte-identical. Hide the distributor's boilerplate
# from the index only for a matched, explicitly delimited plain-text edition.
_PG_START=re.compile(r'^\*{3}\s*START OF (?:THE|THIS) PROJECT GUTENBERG EBOOK\b(.*?)\s*\*{3}[ \t]*\r?$',re.M|re.I)
_PG_END=re.compile(r'^\*{3}\s*END OF (?:THE|THIS) PROJECT GUTENBERG EBOOK\b(.*?)\s*\*{3}[ \t]*\r?$',re.M|re.I)
_NUMBER_LINE=re.compile(rf'^第\s*[{NUMS}]+\s*[回章節节卷部幕篇]$')
_COUPLET=re.compile(r'[\u3400-\u9fff]{4,14}\s+[\u3400-\u9fff]{4,14}')
_FOLDED_COUPLET=re.compile(
    rf'^(第\s*[{NUMS}]+\s*[回章節节卷]\s+([\u3400-\u9fff]{{4,14}})\s+([\u3400-\u9fff]{{4,14}}))\s+(.+)$')
_RULE=re.compile(r'[-_=]{10,}')
_NARRATIVE=re.compile(r'(?:[話话卻却再且][说說]|[只且再][看听聽]|原[来來])')
_CROSS_REFERENCE=re.compile(rf'^第\s*[{NUMS}]+\s*[回章節节卷部幕篇](?:中(?:既|已|所|提到)|里(?:说|提到)|所述|提到|所載|所载|中[，,])')


def plain_edition(body):
    start=_PG_START.search(body,0,65536)
    if not start:return body
    end=_PG_END.search(body,start.end())
    if not end or start[1].strip().casefold()!=end[1].strip().casefold():return body
    lines=body[start.end():end.start()].splitlines()
    if not lines:return body
    # Preserve line numbers, including those of a title printed underneath
    # a chapter number and a printer's rule. Do not flatten poems or dialogue.
    # In some printed books the first few characters of prose are set on the
    # title line, with a column rule even cutting a word in two. Require both
    # balanced title halves, a narrative opening and the rule before merging.
    for i,raw in enumerate(lines):
        if _RULE.fullmatch(raw.strip()):
            lines[i]=''
            continue
        title=_FOLDED_COUPLET.fullmatch(raw.strip())
        if not title or len(title[2])!=len(title[3]):continue
        rule=next((k for k in range(i+1,min(i+4,len(lines))) if _RULE.fullmatch(lines[k].strip())),None)
        if rule is None:continue
        intro=title[4]+''.join(line.strip() for line in lines[i+1:rule])
        if len(intro)>48 or not _NARRATIVE.match(intro):continue
        tail=next((k for k in range(rule+1,min(rule+5,len(lines))) if lines[k].strip()),None)
        if tail is None or CHAPTER.match(lines[tail].strip()):continue
        lines[i]=title[1]
        for k in range(i+1,tail):lines[k]=''
        lines[tail]=intro+lines[tail].lstrip()
    for i,raw in enumerate(lines):
        name=raw.strip()
        if not _NUMBER_LINE.fullmatch(name):continue
        for j in range(i+1,min(i+9,len(lines))):
            second=lines[j].strip()
            if not second:continue
            if _COUPLET.fullmatch(second):
                lines[i]=name+' '+second
                lines[j]=''
            break
    return '\n'*body.count('\n',0,start.end())+'\n'.join(lines)


_EAST_ASIAN=re.compile(r'[\u3400-\u9fff]')
_SENTENCE_BREAK=re.compile(r'[。．！？!?\u2026]+[”’」』\x22]?|[.](?:\s|$)')


def _printing_wraps(body):
    """Detect old fixed-width CJK print lines, not short lines of verse."""
    from collections import Counter
    widths=Counter()
    for line in body[:80000].splitlines():
        if 24<=len(line)<=82 and len(_EAST_ASIAN.findall(line))>=len(line)*.55:
            widths[len(line)]+=1
    return sum(n for _,n in widths.most_common(4))>=60


def _flow_print(text):
    lines=text.split('\n')
    output=[lines[0]]
    for above,line in zip(lines,lines[1:]):
        # Keep short verse, blank lines and sentence boundaries as printed.
        join=(len(above)>=24 and not above.endswith(tuple('。．！？!?…」』”"'))
              and _EAST_ASIAN.search(above) and _EAST_ASIAN.search(line))
        if not join:output.append('\n')
        output.append(line)
    return ''.join(output)


def sections(blocks,*,wrapped=False):
    """Split at real boundaries. Store non-overlapping originals for stable citations."""
    section=0
    heading=''
    number=None
    line_number=0
    seq=0
    section_start=0
    total=0
    breaks=_SENTENCE_BREAK if wrapped else BREAK
    render=_flow_print if wrapped else str
    for label,content,page in blocks:
        total+=len(content)
        if total>MAX_TEXT:raise ValueError('文档正文过长，请分卷导入')
        if label or not page or not section:
            heading=label[:180]
            named=label_id(heading)
            if named and named[0]:number=named[1]
            section+=1
            section_start=seq
        buffer=''
        start=line_number+1
        for raw in content.splitlines()+['']:
            line_number+=1
            line=clean(SPACE.sub(' ',raw))
            match=HEAD.fullmatch(line) if len(line)<=220 else None
            chapter=match[2] if match else (line if len(line)<=110 and CHAPTER.match(line)
                                             and not re.search(r'[。．！？!?]',line)
                                             and not _CROSS_REFERENCE.match(line) else '')
            if chapter:
                if buffer:
                    yield Segment(seq,section,heading,page,start,render(buffer),number)
                    seq+=1
                    buffer=''
                # Count actual sections, including repeated headings separated
                # by prose, just as the streaming reader does after an append.
                if seq>section_start:
                    section+=1
                    section_start=seq
                heading=chapter[:180]
                # A chapter heading followed immediately by a subheading
                # has no paragraph of its own. Keep its number, not its text.
                named=label_id(heading)
                if named and named[0]:number=named[1]
                continue
            if not line:continue
            if not buffer:start=line_number
            buffer+=('\n' if buffer else '')+line
            offset=0
            while len(buffer)-offset>800:
                # Long, punctuation-free lines are common in web fiction.
                window=buffer[offset:offset+800]
                position=max((m.end() for m in breaks.finditer(window) if m.end()>=390),default=0)
                if not position:
                    gap=window.rfind(' ',390,800)
                    position=gap+1 if gap>=390 else 760
                yield Segment(seq,section,heading,page,start,render(window[:position].strip()),number)
                seq+=1
                start+=window[:position].count('\n')
                offset+=position
                if seq>MAX_SEGMENTS:raise ValueError('文档段落过多')
            buffer=buffer[offset:].lstrip()
        if buffer:
            yield Segment(seq,section,heading,page,start,render(buffer),number)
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
    body_links=None
    wrapped=False
    try:
        if kind in ('epub','docx','pptx','odt'):
            blocks=package(data,kind)
        elif kind=='pdf':
            blocks=pdf(data)
        elif kind in ('html','htm','xhtml'):
            label,body,links,body_links=_html_page(data,url,encoding)
            if url and links:
                links=titled_links(links,body)
            title=title or label
            blocks=[('',body,0)]
        else:
            body=decode(data,encoding)
            if kind in ('text','txt'):
                printed=plain_edition(body)
                wrapped=printed is not body and _printing_wraps(printed)
                body=printed
            if kind=='json':
                try:body=json.dumps(json.loads(body),ensure_ascii=False,indent=2)
                except (ValueError,RecursionError):pass
            blocks=[('',body,0)]
        parts=list(sections(blocks,wrapped=wrapped))
    except (BadZipFile,ET.ParseError,KeyError,RuntimeError,NotImplementedError,RecursionError) as exc:
        raise ValueError('文档结构无效、加密或格式不受支持') from exc
    # A page consisting solely of linked chapter headings has no prose.
    # Preserve it for directory navigation, never invent a body to index.
    if not parts and not (url and any(label_id(label) for label,_ in links)):
        raise ValueError('未发现可检索的正文' + ('，扫描件需要文字层' if kind=='pdf' else ''))
    return Document(clean(title or Path(name).stem or '未命名')[:200],kind,parts,links,body_links=body_links)
