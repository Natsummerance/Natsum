"""Stage a relocatable macOS CPython and verify it with its own interpreter."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

PYTHON = 'python3.13'
STDLIB = Path('lib') / PYTHON


def check_prefix(root):
    # A copied Homebrew launcher can run on the builder, but silently loads
    # the original framework and stdlib. Check resolution, not just existence.
    if root.is_symlink():
        raise ValueError('An external Python prefix cannot be bundled')
    root = root.resolve()
    if sys.version_info[:2] != (3, 13) or any(
            Path(prefix).resolve() != root
            for prefix in (sys.prefix, sys.base_prefix, sys.exec_prefix, sys.base_exec_prefix)):
        raise ValueError('Python is using a different installation. Supply a standalone CPython 3.13.')
    binary = root / 'bin' / PYTHON
    if binary.is_symlink() or Path(sys.executable).resolve() != binary:
        raise ValueError('Python launcher leaves the portable runtime')
    for name in ('python', 'python3'):
        link = root / 'bin' / name
        if not link.is_symlink() or os.readlink(link) != PYTHON:
            raise ValueError('Expected a relative interpreter link: ' + name)
    if not (root / STDLIB / 'LICENSE.txt').is_file():
        raise ValueError('Missing CPython license')
    if any(not Path(name).resolve().is_relative_to(root) for name in sys.path):
        raise ValueError('Python import search path leaves the portable runtime')
    import ssl
    import sqlite3
    import sysconfig
    import zipfile
    import lzma
    import multiprocessing
    for module in (ssl, sqlite3, sysconfig, zipfile, lzma, multiprocessing):
        if not Path(module.__file__).resolve().is_relative_to(root / STDLIB):
            raise ValueError('External standard library: ' + module.__name__)
    if Path(sysconfig.get_config_var('BINDIR')).resolve() != root / 'bin':
        raise ValueError('Build directory leaked into portable Python sysconfig')
    with sqlite3.connect(':memory:') as db:
        if db.execute('select 1').fetchone() != (1,):
            raise ValueError('Python SQLite is unavailable')
    if not ssl.create_default_context().cert_store_stats()['x509_ca']:
        raise ValueError('Python TLS trust store is empty')
    if sys.platform == 'darwin':
        if list((root / STDLIB / 'lib-dynload').glob('_tkinter*.so')):
            import _tkinter  # noqa: F401  Check Tcl/Tk @rpath without opening a window.
        dyld = ctypes.CDLL(None)
        image = dyld._dyld_get_image_name
        image.argtypes = [ctypes.c_uint32]
        image.restype = ctypes.c_char_p
        for index in range(dyld._dyld_image_count()):
            path = os.fsdecode(image(index))
            if path.startswith(('/System/', '/usr/lib/')):
                continue
            if not Path(path).resolve().is_relative_to(root):
                raise ValueError('Python loaded a non-portable dynamic library: ' + Path(path).name)
    return {'python': sys.version.split()[0], 'sqlite': sqlite3.sqlite_version, 'ssl': ssl.OPENSSL_VERSION}


def relocate_config(stdlib, prefix):
    # Standalone distributions installed by uv can record the local install
    # prefix in _sysconfigdata. Only rewrite the private staging copy.
    for config in stdlib.glob('_sysconfigdata*.py'):
        text = config.read_text(encoding='utf-8')
        # Raw python-build-standalone archives use /install. uv installations
        # record the absolute prefix instead. Neither may survive packaging.
        if str(prefix) not in text and '"/install/bin"' not in text:
            continue
        text = text.replace(str(prefix), '@NATSUM_PYTHON_ROOT@')
        text = text.replace('/install/', '@NATSUM_PYTHON_ROOT@/').replace('"/install"', '"@NATSUM_PYTHON_ROOT@"')
        config.write_text(text + '''
# Resolve the application bundle at launch, including when moved by Finder.
import sys as _sys
build_time_vars = {
    key: value.replace('@NATSUM_PYTHON_ROOT@', _sys.base_prefix) if isinstance(value, str) else value
    for key, value in build_time_vars.items()
}
''', encoding='utf-8')


def stage_python(prefix, destination):
    """Copy the standalone runtime to a new directory, leaving its source untouched."""
    prefix = Path(prefix).resolve(strict=True)
    destination = Path(destination).absolute()
    if destination.is_symlink() or destination.exists():
        raise FileExistsError(destination)
    if destination.resolve().is_relative_to(prefix):
        raise ValueError('Destination must be separate from the Python installation')
    binary = prefix / 'bin' / PYTHON
    for item in (binary, prefix / STDLIB / 'os.py', prefix / STDLIB / 'LICENSE.txt'):
        if not item.is_file() or not item.resolve().is_relative_to(prefix):
            raise ValueError('Missing standalone Python input: ' + item.name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        dst = Path(tmp) / 'python'
        (dst / 'bin').mkdir(parents=True)
        shutil.copy2(binary, dst / 'bin' / PYTHON)
        for name in ('python', 'python3'):
            (dst / 'bin' / name).symlink_to(PYTHON)
        # The standalone arm64 executable embeds CPython. The optional library
        # for embedding into other applications carries an absolute install ID.
        ignore = shutil.ignore_patterns('site-packages', '__pycache__', '*.pyc', 'pkgconfig',
                                       'test', 'tests', '*.a', 'libpython*.dylib', '.DS_Store')
        shutil.copytree(prefix / 'lib', dst / 'lib', symlinks=True, ignore=ignore)
        for path in dst.rglob('*'):
            if path.is_symlink() and (os.path.isabs(os.readlink(path)) or
                                      not path.resolve(strict=True).is_relative_to(dst.resolve())):
                raise ValueError('Non-portable Python symlink: ' + path.name)
        relocate_config(dst / STDLIB, prefix)
        if (prefix / 'BUILD').is_file():
            shutil.copy2(prefix / 'BUILD', dst / 'BUILD')
        subprocess.run([dst / 'bin' / PYTHON, '-I', '-B', Path(__file__).resolve(), '--check', dst],
                       env={'PATH': '/usr/bin:/bin', 'HOME': tmp}, check=True)
        dst.rename(destination)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_mutually_exclusive_group(required=True)
    command.add_argument('--stage', type=Path, nargs=2, metavar=('PREFIX', 'DESTINATION'))
    command.add_argument('--check', type=Path, help='Use the staged python3.13 -I -B to verify its prefix')
    args = parser.parse_args()
    if args.stage:
        stage_python(*args.stage)
    else:
        print(json.dumps(check_prefix(args.check)))
