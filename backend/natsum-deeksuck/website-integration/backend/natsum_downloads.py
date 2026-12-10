"""Publish only checksum-verified Natsum release assets from the local build output."""
import asyncio
import hashlib
from pathlib import Path
import re

from fastapi.responses import FileResponse

from .core import CoreError

ARTIFACTS = Path(__file__).resolve().parents[2] / 'Natsum/.release/artifacts'
REPOSITORY = 'https://github.com/Natsummerance/Natsum'
ASSET = re.compile(r'Natsum-(\d+\.\d+\.\d+)-(macOS-arm64\.dmg|Windows-x64-Setup\.exe|linux-amd64\.deb)\Z')
PLATFORMS = {'macOS-arm64.dmg': ('macOS', 'Apple Silicon · macOS 13+'),
             'Windows-x64-Setup.exe': ('Windows', 'x64 · 需要 WSL 2'),
             'linux-amd64.deb': ('Linux', 'Debian / Ubuntu · amd64')}


class DownloadCatalog:
    def __init__(self, directory=ARTIFACTS):
        self.directory = Path(directory)
        self.verified = {}

    def entries(self):
        result = []
        try:
            text = (self.directory / 'SHA256SUMS.txt').read_text(encoding='ascii')
        except (OSError, UnicodeError):
            return []
        for line in text.splitlines():
            pieces = line.split()
            if len(pieces) != 2 or not re.fullmatch(r'[a-f0-9]{64}', pieces[0]):
                continue
            digest, name = pieces
            match = ASSET.fullmatch(name)
            path = self.directory / name
            if not match or path.is_symlink() or not path.is_file():
                continue
            stat = path.stat()
            identity = (name, stat.st_size, stat.st_mtime_ns, digest)
            if identity not in self.verified:
                with path.open('rb') as source:
                    self.verified[identity] = hashlib.file_digest(source, 'sha256').hexdigest() == digest
            if not self.verified[identity]:
                continue
            version, platform = match.groups()
            label, detail = PLATFORMS[platform]
            result.append({'name': name, 'version': version, 'platform': label, 'detail': detail,
                           'bytes': stat.st_size, 'sha256': digest,
                           'mirror_url': '/downloads/natsum/' + name,
                           'github_url': REPOSITORY + '/releases/download/v' + version + '/' + name})
        # Publish each platform's latest verified artifact independently. A new
        # Mac release must not be hidden behind older Windows/Linux builds.
        latest={}
        for row in result:
            prior=latest.get(row['platform'])
            if prior is None or tuple(map(int,row['version'].split('.'))) > tuple(map(int,prior['version'].split('.'))):
                latest[row['platform']]=row
        return sorted(latest.values(),
                      key=lambda row: list(PLATFORMS).index(ASSET.fullmatch(row['name'])[2]))


def register_natsum_downloads(app, *, directory=ARTIFACTS):
    catalog = DownloadCatalog(directory)

    @app.get('/api/natsum/downloads')
    async def downloads():
        entries = await asyncio.to_thread(catalog.entries)
        return {'repository_url': REPOSITORY, 'releases_url': REPOSITORY + '/releases',
                'version': max((row['version'] for row in entries),key=lambda value:tuple(map(int,value.split('.'))),default=None), 'assets': entries}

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
