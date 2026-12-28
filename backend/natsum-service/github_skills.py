"""Translate public SKILL.md collections into native, individually installable plugins.

Only add/refresh fetches. Never check out the repository, evaluate its config,
or treat repository-level hooks, MCP servers and plugins as skill components.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata

import host_process
from omlx import ModelError
from zcode_home import _directory, _linked, _write


@dataclass(frozen=True)
class Source:
    id: str
    repo: str
    root: str

    @property
    def url(self):
        return 'https://github.com/' + self.repo

    def matches(self, text):
        return text.strip().rstrip('/').lower() in (
            self.repo.lower(), self.url.lower(), self.url.lower() + '.git')


COLLECTIONS = (
    Source('natsummerance-skills', 'Natsummerance/skills', ''),
    Source('openai-skills', 'openai/skills', 'skills/.curated/'),
    Source('anthropics-skills', 'anthropics/skills', 'skills/'),
    Source('vercel-agent-skills', 'vercel-labs/agent-skills', 'skills/'),
)
_MAX_FILE = 16 * 1024 * 1024
_MAX_TOTAL = 96 * 1024 * 1024
_MAX_COUNT = 12000
_NAME = re.compile(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,79}')
_RESERVED = re.compile(r'^(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[0-9¹²³])(?:\.|$)', re.I)
_MUTATIONS = ('plugins/marketplace/add', 'plugins/marketplace/update', 'plugins/marketplace/remove')
_sync = threading.Lock()
_CLAUDE_SOURCE = {'source': 'github', 'repo': 'anthropics/claude-plugins-official'}
_CLAUDE_DIRS = ['.claude-plugin', 'plugins', 'external_plugins']


def _invalid(detail):
    raise ModelError(422, 'github_skills_invalid', '未更改插件来源，' + detail)


def _validate_path(path):
    """Keep exactly the same supported set on NTFS, APFS and Linux."""
    for part in path.split('/'):
        if (part in ('', '.', '..') or part.lower() == '.git' or part.endswith((' ', '.'))
                or re.search(r'[\x00-\x1f<>:"\\|?*]', part) or _RESERVED.match(part)):
            _invalid('技能目录包含不兼容的文件名')


def _description(source, path, data):
    # Read plain frontmatter for the card only. The original document, including
    # multiline instructions and YAML metadata, goes to the native parser intact.
    text = data[:16384].decode('utf-8-sig', errors='replace').replace('\r\n', '\n')
    if text.startswith('---\n'):
        header = text[4:].partition('\n---')[0]
        match = re.search(r'^description:[ \t]*(.*(?:\n[ \t]+.*)*)', header, re.M)
        if match:
            value = ' '.join(match[1].strip().split())
            value = re.sub(r'^[|>][+-]? ', '', value).strip('"\'')
            if value and value not in ('>', '|'):
                return value[:512]
    return f'{source.repo} · {path}'


class Repository:
    """An isolated Git object database. No GitHub account or shell required."""

    def __init__(self, base, source, stopped):
        self.path = base
        self.source = source
        self.stopped = stopped
        self.deadline = time.monotonic() + 110
        self.git = os.environ.get('NATSUM_GIT') or shutil.which('git')
        self.env = {k: v for k, v in os.environ.items() if k.upper() in {
            'PATH', 'TMPDIR', 'TMP', 'TEMP', 'GIT_EXEC_PATH', 'GIT_SSL_CAINFO',
            'SSL_CERT_FILE', 'SSL_CERT_DIR', 'HTTPS_PROXY', 'NO_PROXY', 'ALL_PROXY'}}
        self.env.update(HOME=str(base), LC_ALL='C', GIT_TERMINAL_PROMPT='0',
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM='1',
                        GIT_ATTR_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='https',
                        GIT_NO_REPLACE_OBJECTS='1', GIT_NO_LAZY_FETCH='1')

    def check(self):
        if self.stopped.is_set():
            raise ModelError(409, 'github_skills_cancelled', '已取消同步技能库')
        if time.monotonic() > self.deadline:
            raise ModelError(504, 'github_skills_timeout', '连接 GitHub 超时，上次同步的技能仍可用')

    def run(self, *args, stdin=None):
        self.check()
        if not self.git:
            raise ModelError(503, 'github_skills_git', '未找到 Natsum 内置 Git，请修复安装')
        args = [self.git, '-c', 'fetch.fsckObjects=true', '-c', 'credential.helper=',
                '-c', 'http.followRedirects=false', '-c', 'gc.auto=0', *args]
        proc = host_process.spawn(args, cwd=self.path, env=self.env, start_new_session=True,
                                  stdin=subprocess.PIPE if stdin else subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        with proc:
            try:
                while True:
                    self.check()
                    try:
                        result, _ = proc.communicate(stdin, timeout=.35)
                        break
                    except subprocess.TimeoutExpired:
                        stdin = None
            finally:
                if proc.poll() is None:
                    try:
                        host_process.stop_group(proc, force=True)
                    except ProcessLookupError:
                        pass
                    proc.communicate()
        if proc.returncode:
            raise ModelError(502, 'github_skills_fetch',
                             f'无法从 GitHub 同步 {self.source.repo}，请检查网络后重试')
        return result

    def fetch(self):
        self.run('init', '--bare', '-q', '--template=')
        self.run('fetch', '-q', '--depth=1', '--no-tags', '--no-recurse-submodules',
                 '--no-auto-maintenance', self.source.url + '.git', 'HEAD')
        commit = self.run('rev-parse', '--verify', 'FETCH_HEAD^{commit}').decode('ascii').strip()
        if not re.fullmatch('[0-9a-f]{40}', commit):
            _invalid('无法确认 GitHub 版本')
        return commit

    def files(self, commit):
        listing = self.run('ls-tree', '-zrl', commit)
        files = {}
        for row in listing.split(b'\0'):
            if not row:
                continue
            metadata, path = row.split(b'\t', 1)
            name = path.decode('utf-8')
            if not name.startswith(self.source.root):
                continue
            mode, kind, oid, size = metadata.decode('ascii').split()
            if kind != 'blob' or mode not in ('100644', '100755'):
                continue  # No submodules or links, even inside a skill.
            files[name] = oid, int(size), mode == '100755'
        return files

    def blobs(self, items):
        # Bound a single batch and verify object identity before any extraction.
        batch = {}
        size = 0
        for oid, length, _ in items:
            batch[oid] = length
            size += length
            if size >= 4 * 1024 * 1024 or len(batch) >= 1024:
                yield from self._batch(batch)
                size, batch = 0, {}
        if batch:
            yield from self._batch(batch)

    def _batch(self, batch):
        stream = self.run('cat-file', '--batch', stdin=''.join(k+'\n' for k in batch).encode())
        offset = 0
        for oid, size in batch.items():
            header = f'{oid} blob {size}\n'.encode()
            if not stream.startswith(header, offset):
                _invalid('GitHub 文件大小校验失败')
            offset += len(header)
            body = stream[offset:offset + size]
            if hashlib.sha1(f'blob {size}\0'.encode() + body, usedforsecurity=False).hexdigest() != oid:
                _invalid('GitHub 文件校验失败')
            offset += size + 1
            yield oid, body


def _groups(files):
    roots = {}
    used = set()
    for path in sorted(files):
        if not path.endswith('/SKILL.md'):
            continue
        _validate_path(path)
        root = path[:-len('/SKILL.md')]
        name = root.rsplit('/', 1)[-1].lower()
        if not _NAME.fullmatch(name):
            _invalid('技能标识不适用于原生插件管理器')
        if name in used:
            name += '-' + hashlib.sha256(root.encode()).hexdigest()[:10]
        if name in used:
            _invalid('技能标识冲突')
        roots[root] = (name, {})
        used.add(name)
    if not roots or len(roots) > 1500:
        _invalid('未找到有效的 SKILL.md 目录或数量过多')
    total = count = 0
    normalized = set()
    for path, item in files.items():
        # A nested collection can have its own parent SKILL.md. Only include
        # each entry under its closest owner, never install siblings implicitly.
        parent = next((str(p) for p in PurePosixPath(path).parents if str(p) in roots), None)
        if not parent:
            continue
        _validate_path(path)
        key = unicodedata.normalize('NFC', path).casefold()
        if key in normalized:
            _invalid('技能文件名在本机存在冲突')
        normalized.add(key)
        total += item[1]
        count += 1
        if item[1] > _MAX_FILE or total > _MAX_TOTAL or count > _MAX_COUNT:
            _invalid('技能库超过大小或文件数量上限')
        roots[parent][1][path[len(parent)+1:]] = item
    return roots


def _json(path, obj):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(obj, stream, ensure_ascii=False, separators=(',', ':'))


def build_marketplace(repo, dest):
    source = repo.source
    commit = repo.fetch()
    groups = _groups(repo.files(commit))
    objects = {item[0]: item for _, files in groups.values() for item in files.values()}
    blobs = dict(repo.blobs(objects.values()))
    plugins = []
    for path, (name, files) in groups.items():
        repo.check()
        folder = dest / 'plugins' / name
        revision = hashlib.sha256()
        for relative, (oid, _, executable) in sorted(files.items()):
            target = folder / 'skills' / name / relative
            target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with target.open('xb') as stream:
                stream.write(blobs[oid])
            if executable and os.name != 'nt':
                target.chmod(0o700)
            revision.update(json.dumps([relative, oid, executable]).encode())
        # Publish per-skill object revisions. Unrelated repository changes
        # must not generate 300+ spurious update badges.
        plugin = dict(name=name, version='0.0.0-git.' + revision.hexdigest()[:12],
                      description=_description(source, path, blobs[files['SKILL.md'][0]]),
                      homepage=source.url + '/tree/' + commit + '/' + path, repository=source.url)
        _json(folder / '.claude-plugin/plugin.json', plugin)
        plugins.append(dict(plugin, source='./plugins/' + name, category='skills'))
    _json(dest / '.claude-plugin/marketplace.json',
          dict(name=source.id, owner=dict(name=source.repo.split('/')[0]),
               description=source.repo, plugins=plugins))
    _json(dest / '.natsum-github.json', dict(repo=source.repo, commit=commit, count=len(plugins)))
    return commit, len(plugins)


class GithubSkills:
    """Only adapt marketplace sources. The native manager still owns all installs."""

    def __init__(self, data_root):
        self.base = Path(data_root).absolute()
        self.root = self.base / 'github-skill-sources'
        self.pending = {}
        self.lock = threading.Lock()

    def _official_transport(self, row):
        """Select ZCode's native sparse Git transport for the large official index.

        Its default zipball request can exceed the CLI's 30-second limit on
        the redirects alone. Keep the original trusted id, repo, validation
        and atomic activation. Never replace a user's pinned/custom source.
        This runs under the registry mutation lock, only on explicit refresh.
        """
        if row.get('id') != 'claude-plugins-official' or row.get('source') != _CLAUDE_SOURCE:
            return
        folder = _directory(self.base, self.base / 'kernel-homes' / 'zcode' / 'plugins')
        path = folder / 'known_marketplaces.json'
        if _linked(path):
            raise ModelError(409, 'storage_symlink', '插件来源配置不能是链接')
        if not path.is_file():
            return
        raw = path.read_bytes()
        try:
            doc = json.loads(raw)
        except (ValueError, UnicodeError):
            return
        if not isinstance(doc, dict) or doc.get('version') != 1 or not isinstance(doc.get('marketplaces'), list):
            return
        matches = [m for m in doc['marketplaces'] if isinstance(m, dict) and m.get('id') == row['id']]
        if len(matches) == 1 and matches[0].get('source') == _CLAUDE_SOURCE and path.read_bytes() == raw:
            matches[0]['source']['sparsePaths'] = _CLAUDE_DIRS
            _write(path, doc)

    def source(self, row):
        origin = row.get('source', {})
        if not isinstance(origin, dict) or origin.get('source') != 'directory':
            return None
        return next((s for s in COLLECTIONS if s.id == row.get('id')
                     and str(self.root / s.id) == origin.get('path')), None)

    def present(self, result):
        if not isinstance(result, dict):
            return result
        for row in [*result.get('marketplaces', []), result.get('marketplace')]:
            if not isinstance(row, dict):
                continue
            source = self.source(row)
            if source:
                row.update(name=source.repo, source={'source': 'github', 'repo': source.repo})
        return result

    def request(self, method, params, exchange):
        if method == 'plugins/cancelOperation':
            key = params.get('operationId')
            with self.lock:
                stop = self.pending.get(key) if isinstance(key, str) else None
                if stop:
                    stop.set()
            reply = exchange(method, params)
            if stop:
                return {'operationId': key, 'cancelled': True}
            return reply
        if method not in _MUTATIONS:
            value = exchange(method, params)
            return self.present(value) if method in ('plugins/overview', 'plugins/list') else value

        key = params.get('operationId')
        if key is not None and (not isinstance(key, str) or not key.strip()):
            raise ModelError(400, 'github_skills_operation', '插件操作标识无效')
        stop = threading.Event()
        with self.lock:
            if key and key in self.pending:
                raise ModelError(409, 'github_skills_pending', '该来源正在同步')
            if key:
                self.pending[key] = stop
        try:
            with _sync:
                if stop.is_set():
                    raise ModelError(409, 'github_skills_cancelled', '已取消同步技能库')
                return self.present(self._change(method, params, exchange, stop))
        except (OSError, UnicodeError) as exc:
            raise ModelError(409, 'github_skills_storage', '未能更新本机技能目录，请检查磁盘和访问权限') from exc
        finally:
            with self.lock:
                self.pending.pop(key, None)

    def _change(self, method, params, exchange, stop):
        raw = params.get('source')
        requested = next((s for s in COLLECTIONS if isinstance(raw, str) and s.matches(raw)), None)
        target = params.get('marketplace')
        if method == 'plugins/marketplace/add' and not requested:
            return exchange(method, params)
        if method == 'plugins/marketplace/remove' and target not in {s.id for s in COLLECTIONS}:
            return exchange(method, params)
        if method == 'plugins/marketplace/update' and target and target not in {s.id for s in COLLECTIONS}:
            if target not in ('zcode-plugins-official', 'claude-plugins-official'):
                return exchange(method, params)

        # Read the real registry. A user-provided marketplace that happens to
        # have the same id is never enrolled in GitHub refresh or cleanup.
        result = exchange('plugins/overview', {'workspace': params['workspace'], 'configScope': 'user'})
        known = {m['id']: m for m in result['marketplaces']}
        if method == 'plugins/marketplace/add':
            if requested.id in known and not self.source(known[requested.id]):
                raise ModelError(409, 'github_skills_collision', '已有同名插件来源，保留原有目录')
            if params.get('dryRun'):
                return exchange(method, params)
            dest = self.root / requested.id
            return self.sync(requested, method, dict(params, source=str(dest)), exchange, stop)
        if method == 'plugins/marketplace/remove':
            owned = self.source(known.get(target, {}))
            reply = exchange(method, params)
            if owned and not reply.get('diagnostics'):
                dest = self.root / owned.id
                if self.owned(owned, dest):
                    shutil.rmtree(dest)
            return reply

        if target is not None and target not in known:
            return exchange(method, params)
        reply = {'marketplaces': [], 'diagnostics': []}
        for name, row in known.items():
            if target is not None and name != target:
                continue
            if stop.is_set():
                raise ModelError(409, 'github_skills_cancelled', '已取消同步技能库')
            # ZCode seed files ship in the application. Updating other
            # marketplaces must not contact the legacy commercial CDN.
            if name == 'zcode-plugins-official':
                reply['marketplaces'].append(row)
                continue
            source = self.source(row)
            args = dict(params, marketplace=name)
            try:
                self._official_transport(row)
                part = (self.sync(source, method, args, exchange, stop) if source
                        else exchange(method, args))
                for key in reply:
                    reply[key].extend(part.get(key, []))
            except ModelError as error:
                if target or stop.is_set():
                    raise
                reply['diagnostics'].append(dict(severity='error', pluginId=name,
                                                 code='marketplace_refresh_failed', message=error.message))
        return reply

    def owned(self, source, dest):
        if _linked(self.root) or _linked(dest) or not dest.is_dir():
            return False
        marker = dest / '.natsum-github.json'
        if _linked(marker) or not marker.is_file() or marker.stat().st_size > 1024:
            return False
        try:
            return json.loads(marker.read_text('utf-8')).get('repo') == source.repo
        except (ValueError, AttributeError):
            return False

    def sync(self, source, method, params, exchange, stop):
        _directory(self.base, self.root)
        dest = self.root / source.id
        if _linked(dest) or (dest.exists() and not self.owned(source, dest)):
            raise ModelError(409, 'github_skills_collision', '技能目录已被占用，原有文件已保留')
        # Stage on the same volume. Never discard the last good source if
        # either Git or the native marketplace activation fails.
        with tempfile.TemporaryDirectory(dir=self.root, prefix='.stage-') as staging:
            stage = Path(staging)
            fresh, previous = stage / 'new', stage / 'previous'
            repo = Repository(stage, source, stop)
            build_marketplace(repo, fresh)
            repo.check()
            if dest.exists():
                dest.rename(previous)
            activated = False
            try:
                fresh.rename(dest)
                reply = exchange(method, params)
                if any(d.get('severity') == 'error' for d in reply.get('diagnostics', ())):
                    return reply
                activated = True
                return reply
            finally:
                if not activated:
                    if dest.exists():
                        dest.rename(fresh)
                    if previous.exists():
                        previous.rename(dest)
