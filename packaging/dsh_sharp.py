"""Validate DSH's locked Apple Silicon image dependencies and repair a staged shell."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MODULES = ROOT / 'runtime/deps/dsh/node_modules'
BASE = 'backend/natsum-dsh/node_modules/'
ADDONS = ('@img/sharp-darwin-arm64', '@img/sharp-libvips-darwin-arm64')


def sha(path):
    with path.open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def locked_files():
    pins = json.loads((ROOT / 'docs/dsh-sharp-darwin-arm64.json').read_text())['packages']
    lock = json.loads((ROOT / 'backend/natsum-dsh/package-lock.json').read_text())['packages']
    files = {}
    for name in ('sharp', *ADDONS):
        pin, package = pins[name], lock['node_modules/' + name]
        if (any(pin[k] != package[k] for k in ('version', 'integrity')) or
                name in ADDONS and lock['node_modules/sharp']['optionalDependencies'][name] != pin['version']):
            raise ValueError('DSH sharp manifest and package-lock disagree: ' + name)
        for path, digest in pin['sha256'].items():
            if PurePosixPath(path).is_absolute() or '..' in PurePosixPath(path).parts:
                raise ValueError('Invalid DSH sharp path: ' + path)
            files[name + '/' + path] = digest
    return files


def check_source(modules=MODULES):
    for name, expected in locked_files().items():
        path = modules / name
        if not path.is_file() or path.resolve() != path or sha(path) != expected:
            raise ValueError('Missing or changed DSH dependency: ' + name +
                             ' (restore the locked optional packages, see backend/natsum-dsh/README.md)')


def inspect_archive(path, *, allow_missing=False):
    expected = {BASE + name: digest for name, digest in locked_files().items()}
    addons = tuple(BASE + name + '/' for name in ADDONS)
    entry = BASE + '@deepseek-ai/dsh/lib/bin.js'
    seen = set()
    with tarfile.open(path, 'r|gz', bufsize=1024 * 1024) as archive:
        for item in archive:
            name = item.name
            key = PurePosixPath(name)
            if (key.is_absolute() or '..' in key.parts or str(key) != name or name in seen or
                    not (item.isfile() or item.isdir())):
                raise ValueError('Unsafe or duplicate kernel entry: ' + name)
            seen.add(name)
            if name in expected:
                if not item.isfile() or hashlib.file_digest(archive.extractfile(item), 'sha256').hexdigest() != expected[name]:
                    raise ValueError('Refusing to replace a different DSH dependency: ' + name)
            elif name == entry and (not item.isfile() or not item.size):
                raise ValueError('Invalid DSH entry point')
            elif item.isfile() and (name.startswith(addons) or any(target.startswith(name + '/') for target in addons)):
                raise ValueError('Unexpected file in DSH native package: ' + name)
        # tarfile tracks the first byte after the last member, before the
        # terminating zero blocks. Keep all existing headers and data verbatim.
        end = archive.offset
    missing = expected.keys() - seen
    if entry not in seen or any(not name.startswith(addons) for name in missing):
        raise ValueError('Missing DSH or sharp entry point in kernel archive')
    if missing and not allow_missing:
        raise ValueError('Incomplete DSH image dependencies: ' + ', '.join(sorted(missing)))
    return missing, seen, end


def append_missing(archive, target, missing, seen, end):
    directories = {str(parent) for name in missing for parent in PurePosixPath(name).parents
                   if str(parent).startswith(BASE + '@img')}
    with gzip.open(archive, 'rb') as source, gzip.GzipFile(
            filename='', fileobj=target, mode='wb', compresslevel=2, mtime=0) as output:
        while end:
            chunk = source.read(min(end, 1024 * 1024))
            if not chunk:
                raise ValueError('Truncated kernel archive')
            output.write(chunk)
            end -= len(chunk)
        with tarfile.open(fileobj=output, mode='w|') as extra:
            for name in sorted(directories - seen):
                info = tarfile.TarInfo(name)
                info.type, info.mode = tarfile.DIRTYPE, 0o755
                extra.addfile(info)
            for name in sorted(missing):
                path = MODULES / name.removeprefix(BASE)
                info = tarfile.TarInfo(name)
                info.size, info.mode = path.stat().st_size, path.stat().st_mode & 0o755
                with path.open('rb') as data:
                    extra.addfile(info, data)


def stage(resources):
    resources = resources.absolute()
    archive, checksum = resources / 'kernels.tgz', resources / 'kernels.sha256'
    if (not resources.is_relative_to(ROOT / '.release') or
            resources.parts[-3:] != ('Natsum.app', 'Contents', 'Resources') or
            any(p.resolve(strict=True) != p or not p.is_file() for p in (archive, checksum))):
        raise ValueError('Only a private staged Natsum.app under .release may be updated')
    if sha(archive) != checksum.read_text().strip():
        raise ValueError('Staged kernel checksum mismatch')
    missing, seen, end = inspect_archive(archive, allow_missing=True)
    if not missing:
        return 0
    check_source()
    with tempfile.NamedTemporaryFile(dir=resources, delete=False) as out:
        partial = Path(out.name)
    digest = partial.with_suffix('.sha256')
    try:
        with partial.open('wb') as target:
            append_missing(archive, target, missing, seen, end)
        inspect_archive(partial)
        digest.write_text(sha(partial) + '\n')
        partial.chmod(0o644)
        os.replace(partial, archive)
        os.replace(digest, checksum)
    finally:
        partial.unlink(missing_ok=True)
        digest.unlink(missing_ok=True)
    return len(missing)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--stage', type=Path, help='Resources in a temporary Natsum.app under .release')
    group.add_argument('--inspect', type=Path, help='check a reusable kernel archive without writing it')
    args = parser.parse_args()
    if args.stage:
        print(json.dumps({'dshSharpFilesAdded': stage(args.stage)}))
    elif args.inspect:
        missing, _, _ = inspect_archive(args.inspect, allow_missing=True)
        if missing:
            check_source()
        print(json.dumps({'dshSharpFilesNeeded': len(missing)}))
    else:
        check_source()
        print('DSH sharp darwin-arm64 verified')
