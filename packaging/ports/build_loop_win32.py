"""Build the pinned Loop Runtime for the Natsum Windows x64 bundle."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
PATCH = Path(__file__).with_name('loop-win32.patch').resolve()
REVISION = '9eb790bdab337c2420172280378364fdb35ded5c'  # soketlabs/loop v0.7.1
LOCK_SHA256 = '138f636afdb6facd5a883c045f67702e61060bd297acc03a42d89f3e1e7cfe03'
TARGET = 'x86_64-pc-windows-gnu'
OUTPUT = ROOT / '.release/cache/loop-win32-x64.exe'


def materialize(source: Path, work: Path) -> Path:
    # Build from the committed tree, never from a possibly modified checkout.
    archive = work / 'loop.tar'
    tree = work / 'loop'
    tree.mkdir()
    subprocess.run(['git', '-C', source, 'archive', '--format=tar', '-o', archive, REVISION],
                   check=True, env={**os.environ, 'GIT_NO_LAZY_FETCH': '1'})
    with tarfile.open(archive) as files:
        files.extractall(tree, filter='data')
    if sha256((tree / 'Cargo.lock').read_bytes()).hexdigest() != LOCK_SHA256:
        raise ValueError('Unexpected upstream Loop dependency lock')
    # Do not let git apply discover or change a parent Natsum repository.
    env = {**os.environ, 'GIT_CEILING_DIRECTORIES': str(work)}
    for flag in (['--check'], []):
        subprocess.run(['git', 'apply', '--whitespace=error', *flag, PATCH],
                       cwd=tree, check=True, env=env)
    return tree


def build(tree: Path, output: Path, jobs: int):
    env = os.environ.copy()
    env.setdefault('CARGO_TARGET_DIR', str(ROOT / '.release/loop-target'))
    env['CARGO_TARGET_DIR'] = str(Path(env['CARGO_TARGET_DIR']).resolve())
    if os.name != 'nt':
        env.setdefault('CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER', 'x86_64-w64-mingw32-gcc')
        env.setdefault('CC_x86_64_pc_windows_gnu', 'x86_64-w64-mingw32-gcc')
        env.setdefault('AR_x86_64_pc_windows_gnu', 'x86_64-w64-mingw32-ar')
    subprocess.run(['cargo', 'build', '--release', '--locked', '--bin', 'loop', '-p', 'loop-cli',
                    '--target', TARGET, '-j', str(jobs)], cwd=tree, env=env, check=True)
    exe = Path(env['CARGO_TARGET_DIR']) / TARGET / 'release/loop.exe'
    inspector = os.environ.get('OBJDUMP', 'objdump' if os.name == 'nt' else 'x86_64-w64-mingw32-objdump')
    info = subprocess.check_output([inspector, '-p', exe], env={**env, 'LC_ALL': 'C'}, text=True)
    dlls = sorted({line.split('DLL Name:')[1].strip().lower()
                   for line in info.splitlines() if 'DLL Name:' in line})
    if 'pei-x86-64' not in info or not dlls or any(
        d.startswith(('libgcc', 'libwinpthread', 'libstdc++', 'msys-', 'cygwin')) for d in dlls
    ):
        raise ValueError(f'Expected a self-contained Windows x64 executable. Imports: {dlls!r}')
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as staging:
        copy = Path(staging) / output.name
        shutil.copy2(exe, copy)
        copy.replace(output)
    print('DLLs', ', '.join(dlls))
    print(sha256(output.read_bytes()).hexdigest(), output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=ROOT / 'upstream/loop')
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--check', action='store_true', help='Only check the pinned tree and apply the patch')
    args = parser.parse_args()
    (ROOT / '.release').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / '.release', prefix='loop-win-') as work:
        tree = materialize(args.source.resolve(), Path(work))
        print('Applied', PATCH.name, 'to', REVISION, flush=True)
        if not args.check:
            build(tree, args.output.resolve(), args.jobs)


if __name__ == '__main__':
    main()
