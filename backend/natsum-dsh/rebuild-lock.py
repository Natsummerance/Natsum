#!/usr/bin/env python3
"""Complete an npm v3 lock's registry provenance without touching node_modules.

Usage: python3 rebuild-lock.py INPUT_LOCK OUTPUT_LOCK EMPTY_CACHE_DIR
The cache contains public npm package/version metadata only. All requests have
individual timeouts, and the output is written only after every entry succeeds.
"""
import concurrent.futures
import hashlib
import json
from pathlib import Path
import sys
import time
import urllib.parse
import urllib.request

if len(sys.argv) != 4:
    raise SystemExit(__doc__)
source, output, cache = map(Path, sys.argv[1:])
lock = json.loads(source.read_text())
if lock.get('lockfileVersion') != 3 or not isinstance(lock.get('packages'), dict):
    raise SystemExit('Expected an npm lockfile v3 with packages')
cache.mkdir(parents=True, exist_ok=True)
entries = {}
for path, item in lock['packages'].items():
    if not path.startswith('node_modules/') or item.get('link'):
        continue
    name = path.rsplit('node_modules/', 1)[-1]
    version = item.get('version')
    if not isinstance(version, str) or not version:
        raise SystemExit(f'Missing version: {path}')
    entries.setdefault((name, version), []).append(path)

def resolve(item):
    name, version = item
    key = hashlib.sha256((name + '\0' + version).encode()).hexdigest()
    saved = cache / f'{key}.json'
    if saved.exists():
        data = json.loads(saved.read_text())
    else:
        url = 'https://registry.npmjs.org/' + urllib.parse.quote(name, safe='') + '/' + urllib.parse.quote(version, safe='')
        last = None
        for attempt in range(2):
            try:
                request = urllib.request.Request(url, headers={'Accept': 'application/json', 'User-Agent': 'Natsum-DSH-lock/1'})
                with urllib.request.urlopen(request, timeout=12) as response:
                    data = json.load(response)
                break
            except Exception as error:
                last = error
                if attempt == 0:
                    time.sleep(.25)
        else:
            raise RuntimeError(f'{name}@{version}: {type(last).__name__}') from last
        saved.write_text(json.dumps(data, ensure_ascii=False))
    dist = data.get('dist', {})
    integrity, tarball = dist.get('integrity'), dist.get('tarball')
    if data.get('name') != name or data.get('version') != version:
        raise RuntimeError(f'{name}@{version}: metadata identity mismatch')
    if not isinstance(integrity, str) or not integrity.startswith('sha512-'):
        raise RuntimeError(f'{name}@{version}: missing SHA-512 integrity')
    if not isinstance(tarball, str) or urllib.parse.urlparse(tarball).hostname != 'registry.npmjs.org':
        raise RuntimeError(f'{name}@{version}: non-registry tarball')
    return item, tarball, integrity

failures = []
with concurrent.futures.ThreadPoolExecutor(max_workers=24) as pool:
    futures = {pool.submit(resolve, item): item for item in entries}
    for future in concurrent.futures.as_completed(futures):
        try:
            item, tarball, integrity = future.result()
            for path in entries[item]:
                entry = lock['packages'][path]
                if entry.get('integrity') not in (None, integrity):
                    raise RuntimeError(f'{path}: existing integrity mismatch')
                entry['resolved'], entry['integrity'] = tarball, integrity
        except Exception as error:
            failures.append(str(error))
if failures:
    print('\n'.join(failures), file=sys.stderr)
    raise SystemExit(f'Could not resolve {len(failures)} package versions; no lock was written')
output.write_text(json.dumps(lock, ensure_ascii=False, indent=2) + '\n')
print(f'Wrote {output}: {sum(map(len, entries.values()))} entries, {len(entries)} package versions')
