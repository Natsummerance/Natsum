"""Resumable prefetch of the official Claude platform tarball for bundled npm."""
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
from http.client import HTTPException
import json
import math
import os
import re
import ssl
from threading import Event
import time
from urllib.request import build_opener, HTTPRedirectHandler, HTTPSHandler, Request

CHUNK = 2 * 1024**2
LIMIT = 512 * 1024**2


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def package(manifest, platform):
    name = 'claude-agent-sdk-' + platform
    lock = json.loads((manifest / 'package-lock.json').read_bytes())
    row = lock['packages']['node_modules/@anthropic-ai/' + name]
    version = row['version']
    url = f'https://registry.npmjs.org/@anthropic-ai/{name}/-/{name}-{version}.tgz'
    if (not re.fullmatch(r'\d+\.\d+\.\d+', version) or row['resolved'] != url
            or not row['integrity'].startswith('sha512-')):
        raise ValueError('Expected a locked official Claude package')
    digest = base64.b64decode(row['integrity'][7:], validate=True)
    if len(digest) != 64:
        raise ValueError('Invalid package digest')
    return url, digest


def download_range(context, url, start, end, deadline, stopped):
    deadline = min(deadline, time.monotonic() + 50)
    if stopped.is_set() or deadline <= time.monotonic():
        raise TimeoutError()
    request = Request(url, headers={'Range': f'bytes={start}-{end}', 'Accept-Encoding': 'identity',
                                    'User-Agent': 'Natsum-Kernel/1'})
    opener = build_opener(NoRedirects(), HTTPSHandler(context=context))
    with opener.open(request, timeout=18) as response:
        header = response.headers.get('Content-Range', '')
        match = re.fullmatch(rf'bytes {start}-{end}/([0-9]{{1,10}})', header)
        if response.status != 206 or not match or response.url != url:
            raise ValueError('Range not supported')
        size = int(match[1])
        if not end < size <= LIMIT or response.headers.get('Content-Encoding', 'identity') != 'identity':
            raise ValueError('Invalid archive response')
        data = bytearray()
        expected = end - start + 1
        while len(data) <= expected:
            if stopped.is_set() or time.monotonic() >= deadline:
                raise TimeoutError()
            block = response.read1(min(65536, expected + 1 - len(data)))
            if not block:
                break
            data.extend(block)
        if len(data) != expected:
            raise OSError('Incomplete archive part')
    return size, data


def fetch(home, manifest, platform, deadline):
    """Caller holds the install lock. Only a complete SHA-512 match reaches npm."""
    url, digest = package(manifest, platform)
    path = home / ('claude-' + digest.hex()[:32] + '.tgz')
    if not path.is_symlink() and path.is_file() and path.stat().st_size <= LIMIT:
        with path.open('rb') as src:
            if hashlib.file_digest(src, 'sha512').digest() == digest:
                return path

    # Share the TLS trust store between workers. Load the supplied CA explicitly
    # for Windows profiles with non-ASCII paths.
    context = ssl.create_default_context(cafile=os.environ.get('SSL_CERT_FILE') or None)
    stopped = Event()
    size, _ = download_range(context, url, 0, 0, deadline, stopped)
    parts = path.with_suffix('.parts')
    parts.mkdir(mode=0o700, exist_ok=True)
    if parts.is_symlink() or parts.resolve() != home.resolve() / parts.name:
        raise ValueError('Invalid cache directory')
    chunks = [parts / str(i) for i in range(math.ceil(size / CHUNK))]

    def part(i):
        start = i * CHUNK
        end = min(size, start + CHUNK) - 1
        target = chunks[i]
        if not target.is_symlink() and target.is_file() and target.stat().st_size == end - start + 1:
            return
        for attempt in range(3):
            try:
                total, data = download_range(context, url, start, end, deadline, stopped)
                if total != size:
                    raise ValueError('Package changed')
                break
            except (OSError, HTTPException):
                if attempt == 2 or time.monotonic() >= deadline or stopped.wait(1 + attempt):
                    raise
        pending = target.with_suffix('.tmp')
        pending.unlink(missing_ok=True)
        with pending.open('xb') as out:
            out.write(data)
        pending.replace(target)

    with ThreadPoolExecutor(max_workers=8) as pool:
        try:
            for done in as_completed([pool.submit(part, i) for i in range(len(chunks))]):
                done.result()
        finally:
            stopped.set()

    tmp = parts / 'archive'
    tmp.unlink(missing_ok=True)
    check = hashlib.sha512()
    with tmp.open('xb') as out:
        for chunk in chunks:
            data = chunk.read_bytes()
            check.update(data)
            out.write(data)
    valid = check.digest() == digest
    if valid:
        tmp.replace(path)
    else:
        tmp.unlink()
    for chunk in chunks:
        chunk.unlink(missing_ok=True)
    try:
        parts.rmdir()
    except OSError:
        pass  # Never remove unrelated files in the cache.
    if not valid:
        raise ValueError('Package checksum mismatch')
    return path
