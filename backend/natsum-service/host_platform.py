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
