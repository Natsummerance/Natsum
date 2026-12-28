"""Rebuild the local, attributed onion directory from pinned public metadata.

The build accepts local paths only. No keyword or browsing history is sent
when building or searching. Use a reviewed upstream revision to refresh.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

ROOT=Path(__file__).resolve().parents[1]
SNAPSHOT=ROOT/'backend/natsum-service/knowledge/onion-directory.json'
RWOS='https://github.com/alecmuffett/real-world-onion-sites/blob/59b61ac89aa1d3dea333b992341817a37fb5f180/README.md'
SOURCE='https://onion.torproject.org/'
HOST=re.compile(r'(?:[a-z0-9-]{1,63}\.)*[a-z2-7]{56}\.onion')
PUBLIC={'www','support','blog','forum','community','manual','tb-manual','metrics',
        'onion','gitlab','check','gettor','donate','newsletter','spec','status'}


def checked(path,expected):
    raw=path.read_bytes()
    if hashlib.sha256(raw).hexdigest()!=expected:
        raise ValueError('Unexpected directory revision')
    return raw.decode('utf-8')


def collect(markdown,official):
    records={}
    def add(title,url,category,source):
        parsed=urlsplit(url)
        if (not HOST.fullmatch(parsed.hostname or '') or parsed.scheme not in ('http','https')
                or parsed.username or parsed.password or parsed.port or parsed.query or parsed.fragment):
            return
        key=parsed.hostname,parsed.path.rstrip('/')
        if source=='torproject.org' and key in records:
            title=records[key]['title']
        records[key]=dict(title=title.strip(),url=url,category=category,source=source)
    category=None
    for line in markdown.splitlines():
        if line.startswith('## '):
            category=line[3:].strip()
            continue
        match=re.fullmatch(r'### \[([^]]+)\]\((https?://[^)\s]+)\).*',line)
        if match and category and category!='Flaky Sites':
            add(match[1],match[2],category,'RWOS')
    domain=None
    for line in official.splitlines():
        label=re.search(r'<li id="([a-z0-9-]+)\.torproject\.org">',line)
        if '<li id="' in line:domain=label[1] if label else None
        link=re.search(r'href="(https?://[^/"]+\.onion/)"',line)
        if link and domain in PUBLIC:
            title='Tor Project' if domain=='www' else 'Tor Project · '+domain
            add(title,link[1],'Tor Project','torproject.org')
    return list(records.values())


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('rwos',type=Path)
    parser.add_argument('tor',type=Path)
    args=parser.parse_args()
    rows=collect(checked(args.rwos,'6d6a1e74b68d60ab1a65aef9e881fd99b9c289e232942cdfd62e6448cd0839fa'),
                 checked(args.tor,'9ca4d328716b532af5529ec4eadef5ad6a5fec09c17660f711d497fd2124a63f'))
    assert len(rows)>120 and any(row['title'].startswith('Tor Project') for row in rows)
    metadata={'source':RWOS,'author':'Alec Muffett','license':'CC BY-SA',
              'adaptation':'Site names, URLs and categories, with selected Tor Project links',
              'additionalSource':SOURCE,'entries':rows}
    SNAPSHOT.write_text(json.dumps(metadata,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
    print(len(rows),'directory records')
