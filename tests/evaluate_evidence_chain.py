"""Offline source retrieval on HotpotQA distractor dev v1 (Yang et al., EMNLP 2018).

Pass the pinned JSON file. Only --split holdout opens the reserved questions.
This measures supporting *documents* after real citation reads, not QA accuracy.
Source numbers are 1-based in the supplied context, never answers or text.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import stat
import sys
from tempfile import TemporaryDirectory
from time import perf_counter
from types import SimpleNamespace
from unicodedata import normalize

SIZE = 46_320_117
DIGEST = '4e9ecb5c8d3b719f624d66b60f8d56bf227f03914f5f0753d6fa1b359d7104ea'
# SHA-256 of newline-joined, lowercase SHA-256(_id) values in each group.
GROUPS = {
    'development': '3b8163e4676003acf6349665808016be70bd76dab406fcb4131507dc7563bd22',
    'bridge': '4e65c17b37d86508ef9440547974f91fd57bb854ac6ac9c8fe2a2e6b992b1175',
    'comparison': '72b3fc646f353405cadd4dc0906418b11fb3ac1327154e6ccd6a5df914ee5946',
}
LIMITS = (3, 8)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def digest(text):
    return sha256(text.encode('utf-8')).hexdigest()


def load_cases(path, split):
    check(split in ('development', 'holdout'), 'Unknown split')
    check(stat.S_ISREG(path.lstat().st_mode), 'Expected a regular local dataset, not a link or device')
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0)
    with os.fdopen(os.open(path, flags | getattr(os, 'O_BINARY', 0)), 'rb') as stream:
        info = os.fstat(stream.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_size == SIZE, 'Expected HotpotQA distractor dev v1')
        raw = stream.read(SIZE + 1)
    check(sha256(raw).hexdigest() == DIGEST, 'Dataset checksum mismatch')

    # Compact v1 JSON, with _id first. Index only IDs, types and byte ranges.
    # Check the whole file digest *before* using these format-specific offsets.
    ids = list(re.finditer(rb'\{"_id":"([a-f0-9]+)"', raw))
    kinds = list(re.finditer(rb'"type":"(bridge|comparison)"', raw))
    check(len(ids) == len(kinds) == len({m[1] for m in ids}) == 7405, 'Unexpected ID/type index')
    pools = {b'bridge': [], b'comparison': []}
    for i, (m, kind) in enumerate(zip(ids, kinds)):
        end = ids[i+1].start() - 1 if i+1 < len(ids) else len(raw) - 1
        check(m.start() < kind.start() < end, 'Type and ID mismatch')
        pools[kind[1]].append((sha256(m[1]).hexdigest(), m.start(), end))
    bridge = sorted(pools[b'bridge'])
    groups = {'development': bridge[:100], 'bridge': bridge[100:400],
              'comparison': sorted(pools[b'comparison'])[:100]}
    seen, selected = set(), []
    for name, entries in groups.items():
        check(digest('\n'.join(x[0] for x in entries)) == GROUPS[name], 'Split mismatch')
        if split == 'development' and name != 'development':
            continue
        for key, start, end in entries:
            row = json.loads(raw[start:end])
            check(digest(row['_id']) == key, 'Record boundary mismatch')
            question = row['question']
            normalized = ' '.join(normalize('NFKC', question).casefold().split())
            qhash = digest(normalized)
            check(normalized and qhash not in seen, 'Empty or repeated question across fixed splits')
            seen.add(qhash)
            if split == 'development' or name != 'development':
                selected.append((name, key, qhash, question, row['context'], row['supporting_facts']))
    return selected


def service_root():
    value = os.environ.get('NATSUM_ACCEPT_SERVICE')
    if value:
        return Path(value).resolve(strict=True)
    for parent in Path(__file__).resolve().parents:
        candidate = parent / 'backend/natsum-service'
        if (candidate / 'knowledge/store.py').is_file():
            return candidate
    raise ValueError('Set NATSUM_ACCEPT_SERVICE to a trusted backend/natsum-service directory')


def service_digest(root):
    paths = [*root.glob('knowledge/*.py'), root / 'knowledge/kSimplifiedVariant.txt',
             root / 'host_platform.py', root / 'host_process.py', root / 'omlx.py']
    h = sha256()
    for path in sorted(paths):
        h.update(path.relative_to(root).as_posix().encode() + b'\0' + sha256(path.read_bytes()).digest())
    return h.hexdigest()


def offline(event, args):
    if event.startswith(('socket.', 'subprocess.')) or event in ('os.system', 'os.exec', 'os.posix_spawn'):
        raise RuntimeError('Network and subprocesses are disabled for this evaluation')


def elapsed(start):
    return round(1000 * (perf_counter() - start), 3)


def evaluate(case, scratch):
    from knowledge import documents, study
    from knowledge.store import Store

    group, key, qhash, question, context, facts = case
    titles = [title for title, _ in context]
    required = list(dict.fromkeys(t for t, _ in facts))
    check(required and len(titles) == len(set(titles)), 'Missing labels or ambiguous context titles')
    # Missing gold sources remain in the denominator. Do not pad, drop or replace cases.
    gold = [titles.index(t)+1 if t in titles else None for t in required]
    row = dict(group=group, idSha256=key, questionSha256=qhash, documents=len(context),
               supportSources=gold, results={})
    with TemporaryDirectory(prefix='.evidence-', dir=scratch) as temp:
        start = perf_counter()
        store = Store(Path(temp), SimpleNamespace(name=None))
        book = store.create('Reading')['id']
        sources = {}
        for number, (title, sentences) in enumerate(context, 1):
            data = (title + '\n' + ''.join(sentences)).encode()
            check(not data.startswith(b'%PDF-'), 'Plain text required')
            name = f'document-{number:02}.txt'
            doc = store.ingest(book, data, name)
            check(not doc['duplicate'] and doc['id'] not in sources, 'Unexpected duplicate document')
            parts = documents.parse(data, name).segments
            check(len(parts) == doc['segments'], 'Unexpected document segmentation')
            sources[doc['id']] = (number, parts)
        row['ingestMs'] = elapsed(start)
        for limit in LIMITS:
            start = perf_counter()
            result = study.search(store, book, question, mode='answer', neural=False, limit=limit)
            search_ms = elapsed(start)
            start = perf_counter()
            items = result['items']
            check(len({x['cid'] for x in items}) == len(items) <= limit, 'Duplicate or excess citations')
            ranks = []
            for hit in items:
                number, parts = sources[hit['source']]
                cited = store.read(hit['cid'], book=book, source=hit['source'], before=0, after=0)
                part, = cited['items']
                seq = hit['seq']
                check(0 <= seq < len(parts) and part['seq'] == seq and part['cid'] == hit['cid']
                      and part['source'] == hit['source'] and part['body'] == hit['body'] == parts[seq].body,
                      'Citation, provenance or text mismatch')
                ranks.append(number)
            row['results'][str(limit)] = dict(sources=ranks,
                supportRanks=[ranks.index(x)+1 if x in ranks else None for x in gold],
                searchMs=search_ms, readMs=elapsed(start))
    return row


def timing(values):
    values = sorted(values)
    return dict(sumMs=round(sum(values), 3), meanMs=round(sum(values)/len(values), 3),
                p95Ms=values[math.ceil(len(values)*.95)-1])


def summary(rows):
    n = len(rows)
    total = sum(len(r['supportSources']) for r in rows)
    out = dict(cases=n, documents=sum(r['documents'] for r in rows),
               documentCounts=Counter(r['documents'] for r in rows), supportDocuments=total,
               ingest=timing(r['ingestMs'] for r in rows))
    for k in LIMITS:
        results = [r['results'][str(k)] for r in rows]
        counts = [sum(v is not None for v in x['supportRanks']) for x in results]
        complete = [None not in x['supportRanks'] for x in results]
        first = sum(1 in x['supportRanks'] for x in results)
        missing = next((r['questionSha256'] for r, ok in zip(rows, complete) if not ok), None)
        out[str(k)] = dict(allFound=sum(complete), allFoundRate=sum(complete)/n,
            covered=sum(counts), coverageRate=sum(counts)/total, coverageCounts=Counter(counts),
            top1Hit=first, top1Rate=first/n, top1Miss=n-first, firstMissing=missing,
            verifiedReads=sum(len(x['sources']) for x in results),
            search=timing(x['searchMs'] for x in results), read=timing(x['readMs'] for x in results))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('dataset', type=Path)
    parser.add_argument('--split', choices=('development', 'holdout'), default='development')
    args = parser.parse_args()
    os.umask(0o077)
    sys.dont_write_bytecode = True
    sys.addaudithook(offline)
    root = service_root()
    evaluator = sha256(Path(__file__).read_bytes()).hexdigest()
    code = service_digest(root)
    cases = load_cases(args.dataset, args.split)
    sys.path.insert(0, str(root))
    start = perf_counter()
    rows = [evaluate(case, args.dataset.parent) for case in cases]
    duration = elapsed(start)
    check(service_digest(root) == code, 'Knowledge code changed during evaluation')
    check(sha256(Path(__file__).read_bytes()).hexdigest() == evaluator, 'Evaluator changed during run')
    groups = {r['group'] for r in rows}
    report = dict(datasetSha256=DIGEST, serviceSha256=code, evaluatorSha256=evaluator,
                  python=sys.version.split()[0], sqlite=sqlite3.sqlite_version,
                  split=args.split, groupSha256=GROUPS, elapsedMs=duration, summary=summary(rows),
                  byGroup={g: summary([r for r in rows if r['group']==g]) for g in sorted(groups)},
                  cases=rows)
    print(json.dumps(report, allow_nan=False, separators=(',', ':')))


if __name__ == '__main__':
    main()
