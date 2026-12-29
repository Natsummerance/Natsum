"""Cross-book check on two independent, frozen Chinese event question sets.

Put pg23962.txt and pg23950.txt from the specified public editions in a
separate directory. This script does not download, distribute or train on
book contents. Retrieval must see only the original text and the query.
"""
import argparse
from hashlib import sha256
import json
from pathlib import Path

from evaluate_book_retrieval import library, evaluate
from live_corpus_retrieval import engine_options, isolated_engine

SETS={
    'journey':(23962,100,
               'bd18088ccb70d3164e3a4bc9805a6ea72095d6cc3891e4f172ed0a3d281292bb',
               '8cde44b6bdbe577fe3f50138a4cfbc46171bebba1db43cc43b57b5129c68f844'),
    'three':(23950,120,
             'ed422e10c16c19af7ca7b09ca0320012e60776b3d7cb054769b8f7d9a19aea7d',
             'a508904b9b0f60eb9c4974f22d8f565d6cfc337e46e31194f68995aa85807604')
}


def check(root,engine,folder,name):
    number,count,digest,questions=SETS[name]
    raw=(folder/f'pg{number}.txt').read_bytes()
    fixture=(Path(__file__).parent/'fixtures'/(name+'-holdout.json')).read_bytes()
    if sha256(raw).hexdigest()!=digest or sha256(fixture).hexdigest()!=questions:
        raise ValueError(f'Unexpected revision for {name}')
    rows=json.loads(fixture)
    lib=library(root/name,raw,f'pg{number}.txt',engine)
    store,book,source=lib
    chapters=[r['chapter'] for r in store.outline(book,source) if r['chapter']]
    if chapters!=list(range(1,count+1)):raise AssertionError('Missing or repeated chapter')
    result={'edition':f'https://www.gutenberg.org/ebooks/{number}','chapters':count,
            'sha256':digest,'questionsSHA256':questions}
    for style,n in (('short',20),('natural',20),('negative',10)):
        group=[r for r in rows if r['style']==style]
        assert len(group)==n and len({r['query'] for r in group})==n
        assert all(len(r['chapters'])==int(style!='negative') for r in group)
        cases=[(r['query'],next(iter(r['chapters']),None)) for r in group]
        result[style]=evaluate(lib,cases)
    return result


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('folder',type=Path)
    engine_options(cli).add_argument('--lexical',action='store_true')
    args=cli.parse_args()
    with isolated_engine(args) as (root,engine):
        result={name:check(root,engine,args.folder,name) for name in SETS}
        print(json.dumps({'engine':engine.name or 'lexical','sets':result},ensure_ascii=False))


if __name__=='__main__':main()

