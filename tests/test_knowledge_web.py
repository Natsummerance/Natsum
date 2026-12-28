"""Public evidence, chapter boundaries and the private Tor transport."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import io
import json
from pathlib import Path
import socket
import sys
import tarfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"backend/natsum-service"))
from knowledge import web, web_evidence as evidence, tor, dns
from knowledge.documents import Document, Segment

INDEX='http://'+'a'*56+'.onion'


class WebScope(unittest.TestCase):
    def test_chapter_index_variant_uses_one_original_heading(self):
        heading='第三回 金陵城起復賈雨村'
        page=web.Page('https://example.org/3',f'<main><h2>{heading}</h2><p>本回正文。</p></main>'.encode(),
                      'html','utf-8','','')
        doc=web.page_document(page,'第三回  金陵城起複賈雨村')
        self.assertEqual(doc.title,heading)
        self.assertEqual(doc.title,doc.segments[0].heading)
        self.assertEqual(web.page_document(page,'紅樓夢').title,'紅樓夢')


    def test_publisher_controls_do_not_become_chapter_evidence(self):
        from knowledge.documents import parse
        html="""<main><header>切换语言 下载本书 更多操作</header>
          <div class="mw-content-ltr mw-parser-output">
            <p><a href="/toc">回目录</a>　<a href="/2">下一回</a></p>
            <div>第一回 春潮</div>
            <p>“下一回”这几个字写在封面上。<sup class="reference">[注一]</sup></p>
            <div class="poem">月色越过了旧墙。</div>
            <ol class="references"><li>校勘说明。</li></ol>
            <div class="licenseContainer">站点许可</div>
            <p><a href="/toc">回目录</a> | <a href="/2">下一回</a></p>
          </div><div class="catlinks">站点分类</div></main>"""
        doc=parse(html.encode(),'chapter.html',url='https://zh.wikisource.org/wiki/Example')
        self.assertEqual(len(doc.segments),1)
        self.assertEqual(doc.segments[0].heading,'第一回 春潮')
        self.assertEqual(doc.segments[0].body,'“下一回”这几个字写在封面上。\n月色越过了旧墙。')
        self.assertIn(('下一回','https://zh.wikisource.org/2'),doc.links)
        self.assertIn('校勘说明',parse(html.encode(),'chapter.html').segments[0].body)

    def test_structured_body_keeps_links_and_text_not_sidebar(self):
        from knowledge.documents import parse
        markup="""<main>网站导航<div itemprop="articleBody"><p>第一行。</p>
          <p><a href="author">作者</a>在这段里说，下一章见。</p>
          <div class="pagination"><a href="/chapter2">第二章 春雷</a></div>
          <p>最后一行。</p></div>其他故事</main>"""
        doc=parse(markup.encode(),'novel.htm',url='https://example.org/chapter1')
        self.assertEqual(doc.segments[0].body,'第一行。\n作者在这段里说，下一章见。\n最后一行。')
        self.assertIn(('第二章 春雷','https://example.org/chapter2'),doc.links)

    def test_scope_and_numbered_chapters(self):
        url='https://example.org/book'
        links=[('第一章 雾港','/1?utm_campaign=social'),('第一章 雾港','/1'),
               ('第二章 明灯','/2#p'),('第一章','https://other.example.org/1'),
               ('第三章','https://example.net/3')]
        def choose(first=1,last=2):
            return web.chapters(SimpleNamespace(links=links),url,first,last)
        self.assertEqual([link for link,_ in choose()],['https://example.org/1','https://example.org/2'])
        for start,end in ((0,1),(1,3),(1,301),(3,2),(True,1)):
            with self.assertRaises(ValueError):choose(start,end)
        links.append(('第二章 另一卷','/3'))
        with self.assertRaisesRegex(ValueError,'多个链接'):choose()
        links[:]=[('第一章','/all#first'),('第二章','/all#second')]
        with self.assertRaisesRegex(ValueError,'共用'):choose()

    def test_public_connection_rechecks_the_entire_dns_answer(self):
        for address in ('127.0.0.1','::1','::ffff:10.0.0.1','169.254.169.254','192.168.1.8','172.16.0.2'):
            records=[(2,1,0,'',(ip,443)) for ip in ('1.1.1.1',address)]
            with patch.object(dns,'addresses',return_value=records),patch.object(socket,'socket') as conn:
                with self.assertRaisesRegex(ValueError,'非公网'):web.direct('example.org',443,5)
                conn.assert_not_called()

    def test_no_public_fallback_or_credential_disclosure(self):
        for q in ('site:internal.example.local','site:10.1.2.3','user@test.example','password=demo',
                  'file:///Users/demo/test','http://name:pwd@site.tld','site:'+urlsplit(INDEX).hostname):
            with self.subTest(q=q), self.assertRaises(ValueError):web.public_query(q)
        for url in ('http://site.test:81/', 'file://site.test/', 'https://site.test/?token=demo',
                    'http://foo.local/', 'https://name@site.test/', INDEX):
            with self.assertRaises(ValueError):web.canonical(url)
        self.assertEqual(web.canonical('https://docs.site.test/文?x=9&utm_source=ref#frag',['site.test']),
                         'https://docs.site.test/%E6%96%87?x=9')


class Evidence(unittest.TestCase):
    def test_multiple_passages_then_follow_up_and_store_only_the_sources(self):
        urls=['https://papers.example/'+str(i) for i in range(6)]
        def get(url,**kw):
            return web.Page(url,b'body','html','utf-8','2026-01-01','')
        def parse(page):
            if page.url==urls[0]:
                parts=['catalogue brass lighthouse','signal white egret','fog in the harbour']
            elif page.url==urls[4]:
                parts=['navigator log east']
            elif page.url==urls[5]:
                parts=['signal white egret']
            else:
                parts=['taxes and letters']
            return Document('book','html',[Segment(i,i,'part '+str(i),3+i,1,text+' '*8+'x '*45)
                                           for i,text in enumerate(parts)],[])
        def rank(q,docs):
            return [.96 if 'signal white' in d or 'navigator log' in d else .001 for d in docs]
        engine=SimpleNamespace(name='ranker',rerank=rank)
        with patch.object(web,'discover',return_value=[{'title':'snippet','url':u} for u in urls]),\
             patch.object(web,'fetch',side_effect=get),patch.object(web,'page_document',side_effect=parse):
            report,pages=web.research('brass lighthouse',questions=['navigator log'],encoder=engine,limit=2)
        self.assertEqual({p.url for p,_ in pages},{urls[0],urls[4]})
        result=next(r for r in report['items'] if r['url']==urls[0])
        self.assertEqual((result['page'],result['section']),(4,'part 1'))
        self.assertIn('signal white egret',result['excerpt'])
        self.assertTrue(set(r['url'] for r in report['leads']).isdisjoint(r['url'] for r in report['items']))
        self.assertNotIn('snippet',str(report))

    def test_embedding_batches_are_atomic_and_cancelled_queries_do_not_finish(self):
        parts=[evidence.Passage(str(i),'name','date','brass key','section',i,.35) for i in range(37)]
        calls=[]
        def encode(docs):
            calls.append(len(docs))
            return [[0.,1.] for _ in docs]
        engine=SimpleNamespace(name='embedder',rerank=lambda q,d:None,query=lambda q:[0.,1.],embed=encode)
        self.assertEqual(evidence.semantic('key',parts,engine,lambda:False),([1.]*37,False))
        self.assertEqual(calls,[16,16,5])
        engine.rerank=lambda q,docs:[1.]*len(docs) if len(docs)==16 else [float('nan')]*len(docs)
        self.assertEqual(evidence.semantic('key',parts,engine,lambda:False),([],False))
        with self.assertRaises(InterruptedError):evidence.semantic('key',parts,engine,lambda:True)


class PublicationLookup(unittest.TestCase):
    def test_book_title_is_a_ranking_signal_not_an_exclusion(self):
        from knowledge import publications
        root='https://zh.wikisource.org/wiki/'
        base=root+'三國演義'
        other=root+'反三國演義/楔子'
        rows=[{'url':other,'title':'反三國演義/楔子'},{'url':root+'答錢玄同書','title':'答錢玄同書'},
              {'url':base,'title':'三國演義'},{'url':base+'_(消歧義)','title':'三國演義 (消歧義)'}]
        with patch.object(web,'lookup',return_value=rows),patch('knowledge.neural.gateway_path',return_value=None):
            hits=web.discover('《三国演义》目录',sites=['zh.wikisource.org'])
        self.assertEqual(hits[0]['title'],'三國演義')
        self.assertEqual({r['title'] for r in hits},{r['title'] for r in rows})
        self.assertEqual(publications.match_work('三国演义','三國演義',base+'/第001回'),1)
        self.assertEqual(publications.match_work('三国演义','三國演義',other),0)
        self.assertFalse(publications.requested_work('比较《三国演义》和《反三国演义》'))
        self.assertFalse(publications.requested_work('《三国演义》书评'))
        self.assertFalse(publications.requested_work('Linux 目录结构'))

    def test_metadata_identifiers_are_validated_before_making_links(self):
        from knowledge import publications
        loc=lambda addr:{'landing_page_url':addr}
        data={'results':[
            {'title':'bad','locations':[loc('https://other.example/abs/1234.55551')]},
            {'title':'paper','locations':[loc('http://arxiv.org/abs/2005.11401')]},
            {'title':'same','doi':'https://doi.org/10.48550/arxiv.2005.11401'},
            {'title':'not an ID','doi':'https://doi.org/10.48550/arXiv.2301.12345?other=1'},
            {'title':'version','doi':'https://doi.org/10.48550/arXiv.2301.12345v2'}]}
        self.assertEqual([r[0] for r in publications.arxiv_records(data)],
                         ['https://arxiv.org/abs/2005.11401','https://arxiv.org/abs/2301.12345v2'])
        books={'docs':[{'id_project_gutenberg':['../x','12?x','1342'],'title':'Pride and Prejudice',
                        'author_name':['Jane Austen']},{'title':'not a book','id_project_gutenberg':'1342'}]}
        self.assertEqual(list(publications.book_records(books)),
                         [('https://www.gutenberg.org/ebooks/1342','Pride and Prejudice','Jane Austen')])

    def test_model_can_open_only_chosen_candidates_without_another_search(self):
        source='https://example.org/book'
        data=web.Page(source,b'brass lighthouse. the old station. '*12,'txt','utf-8','','')
        with patch.object(web,'fetch',return_value=data) as fetch,patch.object(web,'discover') as search:
            report,opened=web.research('brass lighthouse',urls=[source,source+'#toc'],
                                       sites=['example.org'],include_candidates=True)
            self.assertEqual([p.url for p,_ in opened],[source])
            self.assertEqual(report['items'][0]['type'],'passage')
            fetch.assert_called_once()
            search.assert_not_called()
            for urls in ([],[source]*11,['https://elsewhere.example/'],['http://localhost/']):
                with self.assertRaises(ValueError):web.research('brass',urls=urls,sites=['example.org'])
            with self.assertRaises(ValueError):web.research('brass -site:example.org',urls=[source])
            fetch.assert_called_once()

    def test_model_reviews_weak_match_without_indexing_unverified_hit(self):
        source='https://example.org/foreign'
        data=web.Page(source,b'The violet symbol marks an outgoing tide. '*8,'txt','utf-8','','')
        with patch.object(web,'fetch',return_value=data):
            report,opened=web.research('退潮标记',urls=[source],include_candidates=True)
        self.assertEqual(opened,[])
        self.assertEqual(report['items'],[])
        self.assertEqual(report['leads'][0]['evidence'],'preview')
        self.assertIn('violet symbol',report['leads'][0]['preview'])


    def test_discovery_preserves_alternatives_and_separates_catalogs(self):
        source='https://zh.wikisource.org/wiki/'
        pages=[dict(url=source+'三國演義',title='三國演義'),
               dict(url=source+'反三國演義/楔子',title='反三國演義/楔子'),
               dict(url='https://www.gutenberg.org/ebooks/1342',title='Pride and Prejudice',snippet='Jane Austen')]
        def candidate(row,*args):
            return ({'url':row['url'],'title':row['title'],'type':'index','chapters':50},None)
        with patch.object(web,'discover',return_value=pages),patch.object(web,'open_candidate',side_effect=candidate) as opened:
            report,docs=web.research('《三国演义》目录',include_candidates=True)
        self.assertEqual(opened.call_count,2)
        self.assertEqual([i['titleMatch'] for i in report['directories']],['exact','other'])
        self.assertEqual(report['leads'][0]['evidence'],'catalog')
        self.assertFalse(docs)

    def test_unavailable_specialist_can_fall_back_to_metadata(self):
        from knowledge import channels
        sample={'url':'https://arxiv.org/abs/2401.12345','title':'Lighthouses','source':'openalex'}
        calls=[]
        def lookup(channel,q,cancel):
            calls.append((channel,q))
            if channel=='openalex':return [sample]
            raise TimeoutError()
        with patch.object(channels,'records',side_effect=lookup),patch.object(web,'portable',return_value=[]):
            results=channels.search('Lighthouses arxiv site:arxiv.org',5,'deep')
            self.assertEqual([r['url'] for r in results],[sample['url']])
            self.assertIn(('openalex','Lighthouses'),calls)
            calls.clear()
            channels.search('Lighthouses arxiv site:example.org',5,'deep')
            self.assertNotIn('openalex',[c[0] for c in calls])
            self.assertEqual(channels.supplement('Lighthouses arxiv',[sample],lambda:False),[])


class PrivateTransport(unittest.TestCase):
    def test_local_directory_only_returns_onion_records(self):
        with patch('socket.getaddrinfo', side_effect=AssertionError('Unexpected DNS')):
            rows=tor.Onion.directory('Tor Project')['items']
            self.assertIn('Tor Project',rows[0]['title'])
            self.assertTrue(all(row['evidence']=='record' and tor.Onion.validate(row['url']) for row in rows))
            self.assertTrue(tor.Onion.directory('德国之声')['items'])
            self.assertFalse(tor.Onion.directory('no_such_catalog_entry_8740191')['items'])
            for item in json.loads(tor.CATALOG.read_bytes())['entries']:
                tor.Onion.validate(item['url'])

    def test_cancel_before_lookup_never_starts_a_network_process(self):
        with TemporaryDirectory() as root:
            transport=tor.Onion(root)
            with patch.object(transport,'start') as begin:
                with self.assertRaises(InterruptedError):transport.read(INDEX,cancel=lambda:True)
                begin.assert_not_called()

    def test_no_delayed_retry_after_stop_reconnect_or_progress(self):
        with TemporaryDirectory() as root:
            transport=tor.Onion(root)
            first=SimpleNamespace(poll=lambda:None)
            transport.proc=first
            transport.state='connecting'
            with patch.object(transport,'_launch') as launch,patch.object(tor,'_terminate') as stop:
                transport.progress=21
                transport._retry(first,False)
                transport.progress=0
                transport._retry(object(),False)
                stop.assert_not_called()
                transport.stop()
                transport._retry(first,False)
                launch.assert_not_called()
                stop.assert_called_once_with(first)
                self.assertEqual('idle',transport.state)
                transport.cancel.clear()
                transport.proc=first
                transport.state='connecting'
                transport._retry(first,False)
                launch.assert_called_once_with(True)

    def test_launch_failure_is_retryable(self):
        with TemporaryDirectory() as root, patch.object(tor,'installed',return_value=True):
            transport=tor.Onion(root)
            def broken(_):
                transport.state='connecting'
                raise OSError('private directory')
            with patch.object(transport,'_launch',side_effect=broken):
                with self.assertRaisesRegex(ValueError,'Tor 启动失败'):transport.start()
            self.assertEqual('error',transport.state)
            self.assertIsNone(transport.proc)
            self.assertIsNone(transport.port)

    def test_transport_config_must_match_verified_archive(self):
        with TemporaryDirectory() as root:
            name='tor/pluggable_transports/pt_config.json'
            path=Path(root)/name
            path.parent.mkdir(parents=True)
            path.write_text(json.dumps({'bridges':{'obfs4':['obfs4 bad\nUnexpected 1']}}))
            with self.assertRaisesRegex(ValueError,'已更改'):tor._bridge_lines(Path(root))
            with patch.object(tor,'SPEC',{'files':{name:sha256(path.read_bytes()).hexdigest()}}):
                with self.assertRaisesRegex(ValueError,'目录无效'):tor._bridge_lines(Path(root))

    def test_archive_and_extracted_component_checks(self):
        with TemporaryDirectory() as root:
            root=Path(root)
            package=root/'pack.tgz'
            file='data/geoip'
            sample=b'local fixture'
            spec={'files':{file:sha256(sample).hexdigest()},'sha256':'0'*64}
            with tarfile.open(package,'w:gz') as archive:
                entry=tarfile.TarInfo(file)
                entry.size=len(sample)
                archive.addfile(entry,io.BytesIO(b'x'*len(sample)))
            with patch.object(tor,'SPEC',spec):
                with self.assertRaisesRegex(ValueError,'安装包校验失败'):tor.unpack(package,root)
                spec['sha256']=sha256(package.read_bytes()).hexdigest()
                with self.assertRaisesRegex(ValueError,'组件校验失败'):tor.unpack(package,root)
                (root/'receipt.json').write_text(json.dumps(spec))
                with self.assertRaisesRegex(ValueError,'已更改'):tor._verify(root)
                (root/file).write_bytes(sample)
                tor._verify(root)

    def test_onion_over_loopback_socks_remote_name_only(self):
        name=urlsplit(INDEX).hostname.encode('ascii')
        def serve(sock):
            conn,_=sock.accept()
            with conn:
                conn.settimeout(4)
                self.assertEqual(tor._recv(conn,3),b'\x05\x01\x00')
                conn.sendall(b'\x05\x00')
                self.assertEqual(tor._recv(conn,5),b'\x05\x01\x00\x03'+bytes([len(name)]))
                self.assertEqual(tor._recv(conn,len(name)+2),name+b'\x00\x50')
                conn.sendall(b'\x05\x00\x00\x01\x7f\x00\x00\x01\x00\x50')
                request=b''
                while b'\r\n\r\n' not in request:
                    piece=conn.recv(4096)
                    if not piece:break
                    request+=piece
                self.assertIn(b'Host: '+name+b'\r\n',request)
                conn.sendall(b'HTTP/1.1 200 OK\r\nContent-Length: 7\r\n\r\nfixture')
        with TemporaryDirectory() as root,socket.socket() as sock,ThreadPoolExecutor(1) as pool:
            transport=tor.Onion(root)
            sock.bind(('127.0.0.1',0))
            sock.settimeout(5)
            sock.listen()
            transport.port=sock.getsockname()[1]
            transport.state='ready'
            future=pool.submit(serve,sock)
            with patch.object(socket,'getaddrinfo',side_effect=AssertionError('public DNS')):
                page=web.fetch(INDEX,transport=transport,timeout=4)
                self.assertEqual(page.data,b'fixture')
                with self.assertRaises(ValueError):web.fetch('https://example.org/',transport=transport)
            future.result(6)


if __name__=='__main__':unittest.main()
