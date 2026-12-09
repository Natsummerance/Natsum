"""Public immutable asset releases; never applies caching to account/API data."""
import hashlib
import json
from pathlib import Path
import re

BUILD_ID = re.compile(r'^[a-f0-9]{20}$')
VERSIONED = re.compile(r'^/assets/releases/[a-f0-9]{20}/(?:[^/]+/)*[^/]+$')


def entrypoint(root, project):
    fallback = Path(project) / 'web/index.html'
    try:
        manifest = json.loads((Path(root) / 'configs/deeksuck/frontend-build.json').read_text())
        ident = manifest.get('build_id', '')
        if not isinstance(ident, str) or not BUILD_ID.fullmatch(ident):
            return fallback
        target = Path(project) / 'web/releases' / ident / 'index.html'
        if target.is_symlink() or hashlib.sha256(target.read_bytes()).hexdigest() != manifest['index_sha256']:
            return fallback
        return target
    except (OSError, ValueError, KeyError, TypeError):
        return fallback


def cache_policy(request, response):
    # Only successfully served files under a content-addressed public release.
    # Invalid paths, errors, legacy source URLs, auth, API and output routes stay
    # no-store. This is not a suffix rule or a global Cloudflare cache override.
    parts = request.url.path.split('/')
    if (request.method in {'GET', 'HEAD'} and response.status_code in {200, 304}
            and VERSIONED.fullmatch(request.url.path) and not {'.', '..'}.intersection(parts)
            and 'authorization' not in request.headers and 'set-cookie' not in response.headers):
        return 'public, max-age=31536000, immutable'
    if response.headers.get('content-type', '').startswith('text/event-stream'):
        return 'no-store, no-transform'
    return 'no-store'
