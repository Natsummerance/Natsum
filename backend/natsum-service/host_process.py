"""Native process control for framed pipes and owned kernel processes."""
import os
import selectors
import signal
import subprocess
import time

from host_platform import WINDOWS


def readable(pipe, timeout):
    if not WINDOWS:
        with selectors.DefaultSelector() as selector:
            selector.register(pipe, selectors.EVENT_READ)
            return bool(selector.select(timeout))
    import ctypes as c
    from ctypes import wintypes as w
    import msvcrt
    peek = c.WinDLL('kernel32', use_last_error=True).PeekNamedPipe
    peek.argtypes = (w.HANDLE, w.LPVOID, w.DWORD, w.LPVOID, w.LPDWORD, w.LPVOID)
    count = w.DWORD()
    handle = msvcrt.get_osfhandle(pipe if isinstance(pipe, int) else pipe.fileno())
    deadline = time.monotonic() + timeout
    while True:
        if not peek(handle, None, 0, None, c.byref(count), None):
            code = c.get_last_error()
            if code in (109, 232, 233):
                return True  # broken pipe / EOF must unblock the reader
            raise c.WinError(code)
        if count.value:
            return True
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(.01, remaining))


def child_environment(env):
    """Supply Windows OS variables to intentionally filtered worker environments."""
    if not WINDOWS or env is None:
        return env
    env = dict(env)
    for name in ('SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT', 'PATH', 'SYSTEMDRIVE',
                 'PROCESSOR_ARCHITECTURE', 'NUMBER_OF_PROCESSORS', 'PROGRAMFILES', 'PROGRAMDATA',
                 'TEMP', 'TMP', 'USERPROFILE', 'LOCALAPPDATA', 'APPDATA', 'USERNAME'):
        if name in os.environ:
            env.setdefault(name, os.environ[name])
    if env.get('HOME'):
        # Confine caches to the kernel profile. Don't leak a different
        # signed-in CLI's AppData credentials to an isolated provider.
        home = env['HOME']
        env.update(USERPROFILE=home, LOCALAPPDATA=os.path.join(home, 'AppData', 'Local'),
                   APPDATA=os.path.join(home, 'AppData', 'Roaming'))
    if env.get('TMPDIR'):
        env.update(TMP=env['TMPDIR'], TEMP=env['TMPDIR'])
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8')
    return env


def _job(proc):
    import ctypes as c
    from ctypes import wintypes as w
    import weakref

    class Limits(c.Structure):
        _fields_ = [('time', c.c_longlong * 2), ('flags', w.DWORD),
                    ('working_set', c.c_size_t * 2), ('active', w.DWORD),
                    ('affinity', c.c_size_t), ('priority', w.DWORD), ('scheduler', w.DWORD),
                    ('io', c.c_ulonglong * 6), ('memory', c.c_size_t * 4)]

    kernel = c.WinDLL('kernel32', use_last_error=True)
    kernel.CreateJobObjectW.restype = w.HANDLE
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise c.WinError(c.get_last_error())
    handle = w.HANDLE(handle)
    limits = Limits()
    limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    try:
        if not kernel.SetInformationJobObject(handle, 9, c.byref(limits), c.sizeof(limits)):
            raise c.WinError(c.get_last_error())
        if not kernel.AssignProcessToJobObject(handle, w.HANDLE(int(proc._handle))):
            if proc.poll() is None:
                raise c.WinError(c.get_last_error())
            kernel.CloseHandle(handle)
            return
        proc._natsum_job = handle
        proc._release_job = weakref.finalize(proc, kernel.CloseHandle, handle)
    except BaseException:
        kernel.CloseHandle(handle)
        raise


def spawn(*args, **kwargs):
    if not WINDOWS:
        return subprocess.Popen(*args, **kwargs)
    grouped = kwargs.pop('start_new_session', False)
    kwargs['creationflags'] = kwargs.get('creationflags', 0) | subprocess.CREATE_NO_WINDOW
    kwargs['env'] = child_environment(kwargs.get('env'))
    proc = subprocess.Popen(*args, **kwargs)
    if grouped:
        try:
            _job(proc)
        except OSError:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            raise
    return proc


def stop_group(proc, *, force=False):
    if not WINDOWS:
        os.killpg(proc.pid, signal.SIGKILL if force else signal.SIGTERM)
        return
    release = getattr(proc, '_release_job', None)
    if release:
        release()
    elif proc.poll() is None:
        proc.kill() if force else proc.terminate()
