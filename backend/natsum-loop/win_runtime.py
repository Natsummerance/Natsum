r"""Create Loop's Windows runtime metadata with the actual user's SID.

An elevated process can have BUILTIN\Administrators as its default owner.
Loop checks TokenUser even for its local pipe transport. Specify that owner
at creation and inherit the profile's normal ACL (including sandbox grants).
Never take ownership of, truncate, or change permissions on an existing file.
"""
import ctypes as c
from ctypes import wintypes as w
import stat


class _SecurityAttributes(c.Structure):
    _fields_ = [('length', w.DWORD), ('descriptor', w.LPVOID), ('inherit', w.BOOL)]


def prepare_runtime_files(agent, session_dir):
    kernel = c.WinDLL('kernel32', use_last_error=True)
    security = c.WinDLL('advapi32', use_last_error=True)
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    security.OpenProcessToken.argtypes = [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)]
    security.GetTokenInformation.argtypes = [w.HANDLE, w.DWORD, w.LPVOID, w.DWORD, c.POINTER(w.DWORD)]
    security.InitializeSecurityDescriptor.argtypes = [w.LPVOID, w.DWORD]
    security.SetSecurityDescriptorOwner.argtypes = [w.LPVOID, w.LPVOID, w.BOOL]
    kernel.CreateDirectoryW.argtypes = [w.LPCWSTR, c.POINTER(_SecurityAttributes)]
    kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(_SecurityAttributes),
                                   w.DWORD, w.DWORD, w.HANDLE]
    kernel.CreateFileW.restype = w.HANDLE

    def check(ok):
        if not ok:
            raise c.WinError(c.get_last_error())

    # TOKEN_USER begins with a SID pointer into the same buffer. Keep both
    # buffers alive until all calls with the absolute descriptor have returned.
    user = (c.c_void_p * 128)()
    descriptor = (c.c_void_p * 8)()
    token = w.HANDLE()
    check(security.OpenProcessToken(kernel.GetCurrentProcess(), 8, c.byref(token)))  # TOKEN_QUERY
    try:
        check(security.GetTokenInformation(token, 1, user, c.sizeof(user), c.byref(w.DWORD())))
    finally:
        kernel.CloseHandle(token)
    check(security.InitializeSecurityDescriptor(descriptor, 1))
    check(security.SetSecurityDescriptorOwner(descriptor, user[0], False))
    attrs = _SecurityAttributes(c.sizeof(_SecurityAttributes), c.addressof(descriptor), False)

    def require_directory(path):
        meta = path.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise PermissionError('Loop 运行目录不能使用链接')

    for root in {agent, session_dir}:
        require_directory(root)
    run, logs = agent / 'run', agent / 'logs'
    for path in (run, logs):
        if not kernel.CreateDirectoryW(str(path), c.byref(attrs)):
            check(c.get_last_error() == 183)  # ERROR_ALREADY_EXISTS
        require_directory(path)
    for path in (run / 'runtime.lock', run / 'runtime.pid', logs / 'runtime.log', session_dir / 'runtime.lock'):
        # CREATE_NEW and FILE_FLAG_OPEN_REPARSE_POINT. Loop itself verifies
        # ownership, file type and link count on the handle it actually uses.
        handle = kernel.CreateFileW(str(path), 0x40000000, 3, c.byref(attrs), 1, 0x00200080, None)
        if handle == c.c_void_p(-1).value:
            check(c.get_last_error() in (80, 183))  # ERROR_FILE_EXISTS / ERROR_ALREADY_EXISTS
        else:
            kernel.CloseHandle(handle)
