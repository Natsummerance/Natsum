"""Materialize relocatable runtimes and platform-matched Natsum kernels.

Inputs are pinned in desktop-assets-lock.json and windows-vc-runtime.json. This builder
works from a prepared source tree and has no implicit network operations.
"""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

from desktop_assets import ROOT, CACHE, FILES, TARGETS, VC_LOCK, VC_RUNTIME, asset
from portable_python import relocate_config, stage_python

OUT = ROOT / '.release/desktop'
DEPS = ROOT / 'runtime/deps'
IGNORED = {'.bin', '.cache', '.git', '.DS_Store', '.package-lock.json', '__pycache__'}
PLUGINS = ('node-repl-host', 'browser-use-plugin', 'zcode-cua-plugin')
TRIPLES = {'win32-x64': 'x86_64-pc-windows-gnu', 'darwin-x64': 'x86_64-apple-darwin',
           'darwin-arm64': 'aarch64-apple-darwin', 'linux-x64': 'x86_64-unknown-linux-gnu'}


def digest(path):
    with path.open('rb') as src:
        return hashlib.file_digest(src, 'sha256').hexdigest()


def checked_name(raw):
    name = PurePosixPath(raw)
    if name.is_absolute() or '..' in name.parts or '\\' in raw or ':' in raw:
        raise ValueError('Unexpected archive path: ' + raw)
    return name


def copy_stream(source, path, executable=False):
    path.parent.mkdir(exist_ok=True, parents=True)
    with source, path.open('xb') as sink:
        shutil.copyfileobj(source, sink, length=1024 * 1024)
    path.chmod(0o755 if executable else 0o644)


def extract(path, root, select=lambda p: p):
    """Extract selected ordinary files only, without following archive links."""
    if path.suffix in ('.zip', '.whl'):
        with zipfile.ZipFile(path) as z:
            for member in z.infolist():
                if member.is_dir():
                    continue
                dst = select(checked_name(member.filename))
                if dst:
                    copy_stream(z.open(member), root / dst, (member.external_attr >> 16) & 0o111)
    else:
        with tarfile.open(path) as tar:
            for member in tar:
                if member.isfile():
                    dst = select(checked_name(member.name))
                    if dst:
                        copy_stream(tar.extractfile(member), root / dst, member.mode & 0o111)


def python_runtime(target, dest):
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        with tarfile.open(asset(target + '/python')) as t:
            # The Linux terminal database is case-sensitive and cannot be
            # staged on a case-insensitive Mac. CPython needs only bin + lib.
            members = (m for m in t if not m.name.startswith(('python/share/', 'python/include/')))
            t.extractall(tmp, members=members, filter='data')
        source = Path(tmp) / 'python'
        if target.startswith('darwin'):
            stage_python(source, dest / 'python')
        else:
            ignore = shutil.ignore_patterns('test', 'tests', '__pycache__', '*.pyc',
                                            'site-packages', '*.a', 'idlelib', 'turtledemo')
            shutil.copytree(source, dest / 'python', symlinks=True, ignore=ignore)
            if target == 'linux-x64':
                relocate_config(dest / 'python/lib/python3.13', source)
                for link in ('python3', 'python'):
                    file = dest / 'python/bin' / link
                    if file.is_symlink():
                        file.unlink()
                    file.symlink_to('python3.13')


def runtime(target, dest):
    win = target == 'win32-x64'
    dest.mkdir(exist_ok=True, parents=True)
    node = 'node.exe' if win else 'bin/node'

    def paths(name):
        p = PurePosixPath(*name.parts[1:])
        if str(p) == node:
            return PurePosixPath('bin/node.exe' if win else node)
        if str(p) == 'LICENSE':
            return PurePosixPath('LICENSE-Node')
        if str(p).startswith('node_modules/npm/' if win else 'lib/node_modules/npm/'):
            return PurePosixPath('lib') / p if win else p
        return None

    extract(asset(target + '/node'), dest, paths)
    python_runtime(target, dest)
    for item in ('bin/node.exe' if win else node, 'LICENSE-Node', 'lib/node_modules/npm/bin/npm-cli.js',
                 'python/python.exe' if win else 'python/bin/python3.13'):
        if not (dest / item).is_file():
            raise FileNotFoundError(item)


def prune_modules(src, dest, target, platform_packages=()):
    """Filter foreign native packages but keep every runtime JS/WASM module."""
    platforms = set(TARGETS) | {'win32-arm64', 'linux-arm64', 'win10-arm64', 'win10-x64'}
    wanted = {target, target.replace('win32-', 'win10-')}

    def ignore(directory, names):
        parent = Path(directory)
        result = set()
        for name in names:
            full = parent / name
            if name in IGNORED or name.endswith(('.pyc', '.map', '.pdb')) or full.is_symlink():
                result.add(name)
            elif name in platforms and name not in wanted and parent.name in ('prebuilds', 'conpty', '1.25.260303002'):
                result.add(name)
            elif full.relative_to(src).as_posix() in platform_packages:
                result.add(name)
        return result

    shutil.copytree(src, dest, ignore=ignore)


def pi_source():
    candidates = (ROOT/'backend/natsum-pi/node_modules', ROOT.parents[1]/'toolchains/node-tools/pi/node_modules')
    return next((p for p in candidates if (p/'@earendil-works/pi-coding-agent/dist/bundle/cli.js').is_file()), None)


def check_inputs(target):
    # Check the executable inputs compiled from source and the shared,
    # locked JS trees in addition to checking the downloaded archives.
    if target not in TARGETS:
        raise ValueError(target)
    pi = pi_source()
    if not pi:
        raise ValueError('Missing locked Pi tree. Prepare with packaging/pi-assets.py')
    for name, expected in json.loads((ROOT/'docs/pi-runtime-lock.json').read_bytes())['sha256'].items():
        if 'prebuilds/' in name and '/'+target+'/' not in name:
            continue
        if digest(pi/name)!=expected:
            raise ValueError('Pi module differs from lock: '+name)
    lock = json.loads((ROOT/'docs/zcode-runtime-lock.json').read_bytes())
    for relative, field in [('zcode.cjs','entry_sha256'),('provider/zcode-builtin.json','provider_sha256')]:
        if digest(DEPS/'zcode'/relative)!=lock[field]:
            raise ValueError('ZCode file differs from lock: '+relative)
    inputs = [CACHE/('new-api-'+target), DEPS/'dsh/node_modules/@deepseek-ai/dsh/lib/bin.js',
              ROOT/'runtime/py-services/darwin-arm64-cp313/certifi/cacert.pem']
    if target == 'win32-x64':
        inputs.append(CACHE/'loop-win32-x64.exe')
    for p in inputs:
        if not p.is_file() or p.is_symlink() or not p.stat().st_size:
            raise FileNotFoundError(p)
    print('Checked native sources and local builds', target, flush=True)


def npm_tree(target, tree):
    lock = json.loads((ROOT / 'backend/natsum-dsh/package-lock.json').read_text())['packages']
    dsh = tree / 'backend/natsum-dsh/node_modules'
    platform_packages = {name.removeprefix('node_modules/') for name, meta in lock.items()
                         if meta.get('os') or meta.get('cpu')}
    platform_packages.update(row['name'] for key, row in FILES.items() if '/dsh/' in key)
    prune_modules(DEPS / 'dsh/node_modules', dsh, target, platform_packages)
    for key, item in FILES.items():
        if not key.startswith(target + '/dsh/'):
            continue
        extract(asset(key), dsh / item['name'], lambda p: p.relative_to('package'))
    # Never trust accidentally installed versions of shared modules.
    for path in dsh.rglob('package.json'):
        key = 'node_modules/' + path.parent.relative_to(dsh).as_posix()
        if key in lock and json.loads(path.read_bytes()).get('version') != lock[key]['version']:
            raise ValueError('DSH module differs from lock: ' + key)
    pi = tree / 'backend/natsum-pi/node_modules'
    src = pi_source()
    if not src:
        raise ValueError('Missing locked Pi tree. Prepare with packaging/pi-assets.py')
    prune_modules(src, pi, target)
    pi_lock = json.loads((ROOT/'docs/pi-runtime-lock.json').read_text())
    for relative, checksum in pi_lock['sha256'].items():
        if 'prebuilds/' in relative and '/'+target+'/' not in relative:
            continue
        if digest(pi / relative) != checksum:
            raise ValueError('Pi module differs from lock: ' + relative)
    zcode = tree / 'runtime/deps/zcode'
    excluded = {f'packages/{plugin}/node_modules/@img/{dep}-darwin-arm64' for plugin in PLUGINS
                for dep in ('sharp', 'sharp-libvips')}
    excluded.add('packages/zcode-cua-plugin/node_modules/koffi/build/koffi')
    prune_modules(DEPS / 'zcode', zcode, target, excluded)
    for plugin in PLUGINS:
        modules = zcode / 'packages' / plugin / 'node_modules'
        for kind in ('sharp', 'vips'):
            key = target + '/zcode/' + kind
            if key in FILES:
                extract(asset(key), modules / FILES[key]['name'], lambda p: p.relative_to('package'))
    native = 'build/koffi/' + target.replace('-', '_') + '/koffi.node'
    extract(asset('zcode/koffi'), zcode / 'packages/zcode-cua-plugin/node_modules/koffi',
            lambda p: native if str(p) == 'package/' + native else None)
    if not (zcode / 'packages/zcode-cua-plugin/node_modules/koffi' / native).is_file():
        raise ValueError('Missing native ZCode module: ' + native)
    for filename in ('@deepseek-ai/dsh/lib/bin.js', '@deepseek-ai/dsh-llm-pi-ai/package.json',
                     '@img/sharp-' + target + '/package.json', 'node-pty/prebuilds/' + target + ('/conpty.node' if target.startswith('win32') else '/pty.node')):
        if not (dsh / filename).is_file():
            raise ValueError('Missing DSH runtime: ' + filename)


def native_binaries(target, tree):
    win = target == 'win32-x64'
    suffix = '.exe' if win else ''
    deps = tree / 'runtime/deps'

    def binary(key, name, output, executable=None):
        filename = (executable or name) + suffix
        extract(asset(key), deps, lambda p: output if p.name == filename else None)
        (deps / output).chmod(0o755)

    binary(target+'/fd', 'fd', 'file-tools/fd'+suffix)
    extract(asset(target+'/fd'), deps/'file-tools',
            lambda p: p.name if p.name in ('LICENSE-MIT', 'LICENSE-APACHE') else None)
    binary(target+'/opencode', 'opencode', 'opencode/opencode'+suffix)
    loop = 'loop/loop-' + TRIPLES[target] + '/loop' + suffix
    if win:
        (deps / loop).parent.mkdir(parents=True)
        shutil.copy2(CACHE/'loop-win32-x64.exe', deps/loop)
        binary(target+'/chisel', 'chisel', 'chisel/chisel.exe')
    else:
        binary(target+'/loop', 'loop', loop)
        copy_stream(gzip.open(asset(target+'/chisel'), 'rb'), deps/'chisel/chisel', True)
    shutil.copy2(DEPS/'chisel/darwin-arm64/LICENSE', deps/'chisel/LICENSE')
    codex = tree / ('backend/natsum-codex/node_modules/@openai/codex-' + target)
    extract(asset(target+'/codex'), codex, lambda p: p.relative_to('package'))
    triple = {'win32-x64':'x86_64-pc-windows-msvc', 'linux-x64':'x86_64-unknown-linux-musl'}.get(target, TRIPLES[target])
    for filename in ('bin/codex', 'codex-path/rg'):
        (codex/'vendor'/triple/(filename+suffix)).chmod(0o755)
    (deps/'new-api').mkdir()
    shutil.copy2(CACHE/('new-api-'+target), deps/'new-api'/('new-api'+suffix))
    git = deps / 'git'
    with tarfile.open(asset(target+'/git')) as tar:
        tar.extractall(git, filter='data')
    if win:
        # GitHub Desktop ships GNU bash under its sh name. Provide both
        # entry points for harnesses that explicitly discover bash.exe.
        shell = git / 'usr/bin/sh.exe'
        if b'GNU bash, version' not in shell.read_bytes():
            raise ValueError('The locked Git runtime no longer ships Bash')
        shutil.copy2(shell, shell.with_name('bash.exe'))
    else:
        links = {}
        for path in sorted(git.rglob('*')):
            if path.is_symlink():
                source = path.resolve(strict=True)
                if not source.is_file() or not source.is_relative_to(git.resolve()):
                    raise ValueError('Unexpected Git target')
                links[path.relative_to(git).as_posix()] = source.relative_to(git).as_posix()
        # Keep the kernel archive free of links; only these pinned, relative
        # git-core links are recreated at install time.
        (git/'links.json').write_text(json.dumps(links, sort_keys=True))
    shutil.copy2(ROOT/'docs/desktop-assets-lock.json', deps/'desktop-assets-lock.json')
    if target == 'linux-x64':
        shutil.copy2(ROOT/'docs/zcode-linux-native-lock.json', deps/'zcode/LINUX-NATIVE-SOURCE.json')
    for name in ('codex', 'loop', 'opencode', 'dsh'):
        dst = tree / 'licenses' / name
        dst.mkdir(parents=True)
        shutil.copy2(ROOT / 'upstream' / name / 'LICENSE', dst)
    shutil.copytree(ROOT / 'packaging/licenses', tree/'licenses/git')
    (tree/'licenses/pi').mkdir()
    shutil.copy2(ROOT / 'backend/natsum-pi/upstream/LICENSE', tree / 'licenses/pi')


def account_runtime(target, tree):
    common = ROOT / 'runtime/py-services/darwin-arm64-cp313'
    dest = tree / 'runtime/py-services' / (target+'-cp313')
    shutil.copytree(common, dest, ignore=shutil.ignore_patterns(
        'pydantic_core', 'pydantic_core-*.dist-info', '*.so', 'bin', '*.pyc', '__pycache__'))
    extract(asset(target + '/pydantic'), dest)


# Both DSH processes need their own adjacent CRT. Node loads the addon from
# its directory. Long profiles use the engine's temporary junction for both
# the helper and these adjacent libraries. No system DLL or installer is used.
DSH_OFFICE_DIR = 'backend/natsum-dsh/node_modules/@deepseek-ai/libreoffice-kit'
VC_CLIENTS = {
    DSH_OFFICE_DIR + '-win32-x64/bin': 'dsoffice.exe',
    DSH_OFFICE_DIR + '/frame-forwarding/prebuilds/win32-x64': 'frame-forwarding.node',
}


def install_win32_crt(tree, dest):
    destinations = [dest/'bin']
    for path, client in VC_CLIENTS.items():
        if not (tree/path/client).is_file():
            raise FileNotFoundError(client)
        destinations.append(tree/path)
    with zipfile.ZipFile(asset('win32-x64/vc-runtime')) as source:
        for name, sha in VC_RUNTIME['dlls'].items():
            if checked_name(name).name != name or not name.endswith('.dll'):
                raise ValueError('Invalid runtime filename')
            dll = source.read(VC_RUNTIME['directory'] + name)
            if hashlib.sha256(dll).hexdigest() != sha:
                raise ValueError('Mismatched Visual C++ runtime: ' + name)
            for directory in destinations:
                with (directory/name).open('xb') as f:
                    f.write(dll)
    notice = VC_LOCK.with_suffix('.txt')
    target = tree/'licenses/microsoft'
    target.mkdir(parents=True, exist_ok=True)
    for file in (VC_LOCK, notice):
        shutil.copyfile(file, target/file.name)


def archive_tree(tree, dest):
    def normalize(entry):
        if entry.issym():
            return None
        if not (entry.isdir() or entry.isfile()):
            raise ValueError('Invalid kernel entry: ' + entry.name)
        entry.uid = entry.gid = 0
        entry.uname = entry.gname = ''
        entry.mtime = 0
        entry.mode = 0o755 if entry.isdir() or entry.mode & 0o111 else 0o644
        return entry

    archive = dest / 'kernels.tgz'
    with tarfile.open(archive, 'w:gz', compresslevel=5, dereference=True) as bundle:
        for root, dirs, filenames in os.walk(tree):
            dirs.sort()
            for name in sorted(filenames):
                path = Path(root) / name
                if path.is_symlink() or name.endswith(('.map', '.pdb', '.pyc')):
                    continue
                bundle.add(path, arcname=path.relative_to(tree).as_posix(), recursive=False, filter=normalize)
    (dest/'kernels.sha256').write_text(digest(archive)+'\n')


def build(target, stage, *, runtime_only=False):
    if stage.exists():
        raise FileExistsError('A staging directory already exists: ' + str(stage))
    if not runtime_only:
        check_inputs(target)
    stage.parent.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=stage.parent) as tmp:
        dest = Path(tmp)/'resources'
        runtime(target, dest)
        print(target, 'node and python ready', flush=True)
        if not runtime_only:
            tree = Path(tmp)/'kernels'
            npm_tree(target, tree)
            print(target, 'native JS modules ready', flush=True)
            native_binaries(target, tree)
            account_runtime(target, tree)
            if target == 'win32-x64':
                from windows_office import apply as patch_office
                patch_office(tree/DSH_OFFICE_DIR)
                install_win32_crt(tree, dest)
            print(target, 'binary inputs checked', flush=True)
            archive_tree(tree, dest)
        dest.rename(stage)
        print(target, 'ready', stage, flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('target', choices=TARGETS)
    parser.add_argument('--stage', type=Path)
    parser.add_argument('--runtime-only', action='store_true')
    args = parser.parse_args()
    build(args.target, args.stage or OUT / args.target, runtime_only=args.runtime_only)
