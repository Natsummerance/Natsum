"""Publish only checksum-verified Natsum release assets from the local build output."""
import asyncio
import hashlib
import os
from pathlib import Path
import re
import stat
from threading import Lock

from fastapi.responses import FileResponse

from .core import CoreError

ARTIFACTS = Path(__file__).resolve().parents[2] / 'Natsum/.release/artifacts'
REPOSITORY = 'https://github.com/Natsummerance/Natsum'
PLATFORMS = {'macOS-arm64.dmg': ('macOS', 'Apple Silicon · macOS 13.5+'),
             'macOS-x64.dmg': ('macOS', 'Intel · macOS 13.5+'),
             'Windows-x64-Setup.exe': ('Windows', 'Windows 10+ · x64'),
             'linux-amd64.deb': ('Linux', 'Debian 12+ / Ubuntu 22.04+ · amd64'),
             'linux-amd64.tar.gz': ('Linux', '便携包 · amd64 · .tar.gz')}
VERSION = r'(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}'
ASSET = re.compile(r'Natsum-(' + VERSION + ')-(' + '|'.join(map(re.escape, PLATFORMS)) + r')\Z')


def _version(value):
    return tuple(map(int, value.split('.')))


def _identity(info):
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class DownloadCatalog:
    def __init__(self, directory=ARTIFACTS):
        self.directory = Path(directory)
        self.verified = {}
        self.lock = Lock()

    def _verified_size(self, name, digest):
        path = self.directory / name
        try:
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 4 * 1024**3:
                return None
            # 同名替换可保留 mtime 和大小。换文件或校验和后必须重算，防止沿用旧包的验证结果。
            identity = _identity(info)
            key = (identity, digest)
            if self.verified.get(name, (None,))[0] != key:
                with path.open('rb') as source:
                    if _identity(os.fstat(source.fileno())) != identity:
                        return None
                    actual = hashlib.file_digest(source, 'sha256').hexdigest()
                if _identity(path.lstat()) != identity:
                    return None
                self.verified[name] = (key, actual == digest)
            return info.st_size if self.verified[name][1] else None
        except OSError:
            # 发布过程中文件可能正在交换，保持其他平台可下载。
            return None

    def entries(self):
        # 多个客户端同时检查新版时，同一批大安装包只在工作线程中验证一次。
        with self.lock:
            return self._entries()

    def _entries(self):
        try:
            text = (self.directory / 'SHA256SUMS.txt').read_text(encoding='ascii')
        except (OSError, UnicodeError):
            return []
        candidates = {suffix: {} for suffix in PLATFORMS}
        for line in text.splitlines():
            pieces = line.split()
            if len(pieces) != 2 or not re.fullmatch(r'[a-f0-9]{64}', pieces[0]):
                continue
            digest, name = pieces
            match = ASSET.fullmatch(name)
            if not match:
                continue
            version, suffix = match.groups()
            candidates[suffix][version] = None if version in candidates[suffix] else digest
        # 同一系统可有不同 CPU 或安装方式。逐个后缀选择最新有效包，不再互相覆盖。
        result = []
        for suffix, versions in candidates.items():
            for version in sorted(versions, key=_version, reverse=True):
                digest = versions[version]
                name = f'Natsum-{version}-{suffix}'
                size = digest and self._verified_size(name, digest)
                if not size:
                    continue
                label, detail = PLATFORMS[suffix]
                if label == 'Windows' and _version(version) < (0, 2, 19):
                    detail = 'x64 · 需要 WSL 2'
                if suffix == 'linux-amd64.deb' and _version(version) < (0, 2, 19):
                    detail = 'Debian / Ubuntu · amd64'
                result.append({'name': name, 'version': version, 'platform': label, 'detail': detail,
                               'bytes': size, 'sha256': digest,
                               'mirror_url': '/downloads/natsum/' + name,
                               'github_url': REPOSITORY + '/releases/download/v' + version + '/' + name})
                break
        return result


def register_natsum_downloads(app, *, directory=ARTIFACTS):
    catalog = DownloadCatalog(directory)

    @app.get('/api/natsum/downloads')
    async def downloads():
        entries = await asyncio.to_thread(catalog.entries)
        return {'repository_url': REPOSITORY, 'releases_url': REPOSITORY + '/releases',
                'version': max((row['version'] for row in entries), key=_version, default=None), 'assets': entries}

    @app.get('/downloads/natsum/{name}', include_in_schema=False)
    async def asset(name: str):
        if not ASSET.fullmatch(name):
            raise CoreError('下载文件不存在', 404, 'not_found')
        entries = await asyncio.to_thread(catalog.entries)
        row = next((item for item in entries if item['name'] == name), None)
        if row is None:
            raise CoreError('该版本尚未同步，请使用 GitHub 发布页', 404, 'download_unavailable')
        return FileResponse(catalog.directory / name, filename=name, media_type='application/octet-stream',
                            headers={'X-Checksum-SHA256': row['sha256'], 'Cache-Control': 'public, max-age=3600'})
