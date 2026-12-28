"""Host ABI, exclusive leases and liveness for both the launcher and service."""
import os
from pathlib import Path
import platform
import sys

WINDOWS = os.name == 'nt'
EXE = '.exe' if WINDOWS else ''
# In a translated process the executable's architecture, not the physical
# machine, determines the ABI of Python extensions and Node add-ons.
ARCH = 'arm64' if platform.machine().lower() in ('arm64', 'aarch64') else 'x64'
if WINDOWS:
    ARCH = 'x64'  # x64 release, also when emulated by Windows on ARM
TARGET = f'{sys.platform}-{ARCH}'
TRIPLE = {
    'darwin-arm64': 'aarch64-apple-darwin',
    'darwin-x64': 'x86_64-apple-darwin',
    'win32-x64': 'x86_64-pc-windows-msvc',
    'linux-x64': 'x86_64-unknown-linux-gnu',
    'linux-arm64': 'aarch64-unknown-linux-gnu',
}.get(TARGET)
CODEX_TRIPLE = TRIPLE.replace('linux-gnu','linux-musl') if TRIPLE else None
LOOP_TRIPLE = 'x86_64-pc-windows-gnu' if WINDOWS else TRIPLE


def node_executable(*, path=None):
    """Use the desktop runtime. Source checkouts may provide an explicit PATH."""
    bundled = os.environ.get('NATSUM_NODE')
    if bundled:
        candidates = [Path(bundled)]
    else:
        # On Windows shutil.which may implicitly search the current directory
        # before PATH. A project must never provide our privileged launcher.
        search = os.environ.get('PATH', os.defpath) if path is None else path
        candidates = (Path(part.strip('"')) / ('node' + EXE)
                      for part in search.split(os.pathsep) if part)
    for candidate in candidates:
        if candidate.is_absolute() and candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    raise FileNotFoundError('Natsum Node 运行时不可用')


def data_root():
    if WINDOWS:
        return Path(os.environ.get('LOCALAPPDATA') or Path.home() / 'AppData/Local') / 'Natsum'
    if sys.platform == 'darwin':
        return Path.home() / 'Library/Application Support/Natsum'
    return Path(os.environ.get('XDG_DATA_HOME') or Path.home() / '.local/share') / 'Natsum'


def user_home():
    return Path.home() / '.natsum'


def plugin_home(root):
    data = Path(root).absolute()
    selected = os.environ.get('NATSUM_PLUGIN_ROOT')
    if WINDOWS and selected and Path(os.environ.get('NATSUM_DATA_ROOT','')) == data:
        return Path(selected)
    return data/'plugins'


def managed_plugin_mount(root, path):
    if not WINDOWS or not os.environ.get('NATSUM_PLUGIN_ROOT'):
        return False
    data = Path(root).absolute()
    if data != Path(os.environ.get('NATSUM_DATA_ROOT','')):
        return False
    names = {data/'kernel-homes/zcode/plugins':'zcode',
             data/'github-skill-sources':'github-skill-sources'}
    if path not in names or not path.is_junction():
        return False
    parent = plugin_home(data)
    target = parent/names[path]
    return (not parent.is_symlink() and not parent.is_junction()
            and target.is_dir() and not target.is_symlink() and not target.is_junction()
            and Path(os.readlink(path).removeprefix('\\\\?\\')) == target)


def profile_link(path):
    parts = path.parts
    return (parts == ('native-controls', 'zcode', 'storage', 'cli', 'plugins') or
            len(parts) == 9 and parts[0] == 'native-sessions' and
            parts[3:5] == ('zcode', 'native-state') and parts[6:] == ('storage', 'cli', 'plugins'))


def relink_profiles(legacy, root, previous_store=None, current_store=None):
    """Rebase only known private metadata and Natsum's own absolute links.

    No workspace or session contents are opened. Walk precisely the profile
    layout, never crossing a symlink even when the old target is now absent.
    """
    import json
    import tempfile
    def linked(path):
        return path.is_symlink() or WINDOWS and path.is_junction()

    def paths(base, pattern):
        part, *rest = pattern
        if not base.is_dir() or linked(base):
            return
        for path in base.iterdir() if part == '*' else (base / part,):
            if rest:
                yield from paths(path, rest)
            else:
                yield path

    def replace_link(link, new):
        if WINDOWS:
            import _winapi
            link.rmdir()
            _winapi.CreateJunction(str(new), str(link))
        else:
            from uuid import uuid4
            temporary = link.parent / ('.relink-' + uuid4().hex)
            temporary.symlink_to(new, target_is_directory=True)
            try:
                os.replace(temporary, link)
            finally:
                temporary.unlink(missing_ok=True)

    old_plugins = legacy / 'kernel-homes/zcode/plugins'
    plugins = root / 'kernel-homes/zcode/plugins'
    for pattern, old, new in (
        ('native-controls/zcode/storage/cli/plugins', old_plugins, plugins),
        ('native-sessions/*/*/zcode/native-state/*/storage/cli/plugins', old_plugins, plugins),
        ('kernel-homes/zcode/.zcode/AGENTS.md', legacy / 'features/.gloom/AGENTS.md', root / 'features/.gloom/AGENTS.md'),
    ):
        for link in paths(root, pattern.split('/')):
            if not linked(link):
                continue
            target = Path(os.readlink(link).removeprefix('\\\\?\\'))
            if target == old and (not WINDOWS or link.is_junction()):
                replace_link(link, new)
    # Known local marketplace entries use absolute directory sources.
    mappings = [(legacy / folder, root / folder)
                for folder in ('github-skill-sources', 'kernel-homes/zcode/plugins')]
    if current_store is not None and previous_store is not None:
        mappings.append((previous_store,current_store))
    for name in ('known_marketplaces.json', 'installed_plugins.json'):
        files = (paths(current_store, ['zcode',name]) if current_store is not None
                 else paths(root, ['kernel-homes', 'zcode', 'plugins', name]))
        for file in files:
            if linked(file) or not file.is_file() or file.stat().st_size > 16*1024*1024:
                continue
            def rewrite(value):
                if isinstance(value, list):
                    return [rewrite(x) for x in value]
                if isinstance(value, dict):
                    return {k: rewrite(v) for k, v in value.items()}
                if isinstance(value, str):
                    for old, new in mappings:
                        before = str(old)
                        if value == before or value.startswith(before + os.sep):
                            return str(new) + value[len(before):]
                return value
            try:
                original = json.loads(file.read_bytes())
            except (ValueError, UnicodeError):
                continue
            updated = rewrite(original)
            if updated != original:
                with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as temp:
                    temp.write(json.dumps(updated, ensure_ascii=False).encode())
                    temp.flush()
                    os.fsync(temp.fileno())
                os.replace(temp.name, file)


def claim_user_home(legacy, root=None):
    """Move only Natsum-owned user state under the desktop launch lease.

    Each rename is the durable marker for one entry. A restart continues with
    the remaining source entries, without reading sessions or copying secrets.
    Installed runtimes, updater receipts and Electron caches keep their paths.
    """
    import json
    import re
    import stat
    import tempfile
    root = Path(root) if root is not None else user_home()
    legacy = Path(legacy)
    root.mkdir(parents=True, exist_ok=True, mode=0o700)

    def checked(path):
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or (WINDOWS and
                info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise ValueError('Natsum 数据路径不能为链接：' + str(path))
        if not WINDOWS and info.st_uid != os.getuid():
            raise ValueError('Natsum 数据目录所有者不符')
        return info

    root_stat = checked(root)
    if not WINDOWS and root_stat.st_mode & 0o077:
        root.chmod(0o700)
    if not legacy.exists() or legacy.samefile(root):
        return root
    checked(legacy)
    names = {'native-sessions', 'native-controls', 'kernel-homes', 'features',
             'remote', 'deeksuck', 'cc-switch.json', 'knowledge', 'github-skill-sources', 'plugins'}
    entries = sorted(path for path in legacy.iterdir() if path.name in names or
                     re.fullmatch(r'natsum\.sqlite(?:-(?:wal|shm|journal)|\.runs-[a-f0-9]+\.lock)?', path.name))
    journal = root / '.desktop-move.json'
    def family(folder):
        out = {}
        for suffix in ('', '-shm', '-wal', '-journal'):
            path = folder / ('natsum.sqlite' + suffix)
            if os.path.lexists(path):
                info = checked(path)
                if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                    raise ValueError('Natsum 会话数据库必须是独立普通文件')
                out[path.name] = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
        return out
    previous, current = family(legacy), family(root)
    # Never pair a new SQLite file with an unrelated journal or WAL. During a
    # legitimate interrupted move, validate the original file identities first.
    resuming = os.path.lexists(journal)
    if resuming:
        info = checked(journal)
        if not stat.S_ISREG(info.st_mode) or info.st_size > 4096 or info.st_nlink != 1:
            raise ValueError('Natsum 迁移记录无效')
        recorded = json.loads(journal.read_bytes())
        if recorded != {**previous, **current}:
            raise ValueError('迁移中断后会话文件发生了变化，已保留原数据')
    elif previous and current:
        raise ValueError('新旧 Natsum 数据目录均有会话文件，已保留两份数据')
    if previous and 'natsum.sqlite' not in {**previous, **current}:
        raise ValueError('旧会话数据库缺失，已保留全部日志')
    for source in entries:
        info = checked(source)
        dest = root / source.name
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise ValueError('无法迁移此 Natsum 数据项：' + source.name)
        if os.path.lexists(dest):
            raise ValueError('新旧 Natsum 数据目录均有 ' + source.name + '，已保留两份数据')
        if info.st_dev != root_stat.st_dev:
            raise ValueError('Natsum 原数据与用户目录不在同一卷，未移动原数据')
    if previous and not resuming:
        with tempfile.NamedTemporaryFile(dir=root, prefix='.db-move-', delete=False) as temp:
            temp.write(json.dumps(previous).encode('ascii'))
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp.name, journal)
    for source in entries:
        source.rename(root / source.name)
    if resuming or entries:
        relink_profiles(legacy, root)
    if resuming or previous:
        journal.unlink()
    return root


def lock_exclusive(file, *, blocking=True):
    """Retained for the lifetime of the file object, including empty lease files."""
    if not WINDOWS:
        import fcntl
        fcntl.flock(file, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
        return
    import ctypes as c
    import msvcrt
    from ctypes import wintypes as w
    kernel = c.WinDLL('kernel32', use_last_error=True)
    lock = kernel.LockFileEx
    lock.argtypes = (w.HANDLE, w.DWORD, w.DWORD, w.DWORD, w.DWORD, w.LPVOID)
    lock.restype = w.BOOL
    # Synchronous handle. A byte past EOF can be locked without adding
    # a sentinel byte or changing the file position shared by other code.
    overlapped = (c.c_size_t * 5)()
    flags = 2 if blocking else 3  # LOCKFILE_EXCLUSIVE_LOCK [| FAIL_IMMEDIATELY]
    if not lock(msvcrt.get_osfhandle(file.fileno()), flags, 0, 1, 0, c.byref(overlapped)):
        error = c.get_last_error()
        if error == 33:
            raise BlockingIOError('Natsum lease already held')
        raise c.WinError(error)


def alive(pid):
    """Windows os.kill(pid, 0) terminates a process. Never probe with it there."""
    if type(pid) is not int or not 1 < pid < 2**31:
        return False
    if not WINDOWS:
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
    import ctypes as c
    from ctypes import wintypes as w
    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.OpenProcess.argtypes = (w.DWORD, w.BOOL, w.DWORD)
    kernel.OpenProcess.restype = w.HANDLE
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
    if not handle:
        return c.get_last_error() != 87
    try:
        return kernel.WaitForSingleObject(w.HANDLE(handle), 0) != 0
    finally:
        kernel.CloseHandle(w.HANDLE(handle))
