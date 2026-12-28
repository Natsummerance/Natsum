"""Windows handle implementation for host_fs. Imported on Windows only."""
import builtins
import ctypes as c
from ctypes import wintypes as w
import errno
import msvcrt
import os
from pathlib import Path
import stat

# Marker bits are private to this module, never passed to the CRT.
O_CLOEXEC, O_DIRECTORY, O_NOFOLLOW, O_NONBLOCK = 1 << 23, 1 << 24, 1 << 25, 1 << 26
_kernel = c.WinDLL('kernel32', use_last_error=True)
_create = _kernel.CreateFileW
_create.argtypes = (w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE)
_create.restype = w.HANDLE
_INVALID = w.HANDLE(-1).value
_close = _kernel.CloseHandle
_close.argtypes = (w.HANDLE,)
_info = _kernel.GetFileInformationByHandleEx
_info.argtypes = (w.HANDLE, c.c_int, w.LPVOID, w.DWORD)
_info.restype = w.BOOL
_final_path = _kernel.GetFinalPathNameByHandleW
_final_path.argtypes = (w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD)
_final_path.restype = w.DWORD


def valid_component(name):
    return (isinstance(name, str) and name not in ('', '.', '..') and
            not any(x in name for x in ('/', '\\', ':', '\0')) and
            not os.path.isreserved(name))


def extended(path):
    value = os.path.abspath(path)
    if value.startswith('\\\\?\\'):
        return value
    if value.startswith('\\\\'):
        return '\\\\?\\UNC\\' + value[2:]
    return '\\\\?\\' + value


class _Pin:
    __slots__ = ('handle', 'path', 'parent')

    def __init__(self, handle, name, parent):
        self.handle, self.path, self.parent = handle, name, parent

    def __del__(self):
        _close(self.handle)

    def checked(self):
        buf = c.create_unicode_buffer(32768)
        n = _final_path(self.handle, buf, len(buf), 0)
        if not n or n >= len(buf):
            raise c.WinError(c.get_last_error())
        if os.path.normcase(buf.value) != os.path.normcase(self.path):
            raise PermissionError(errno.EACCES, 'Workspace directory changed')
        return self.path


class _Directory:
    __slots__ = ('pin',)

    def __init__(self, pin):
        self.pin = pin


def _path(name, parent):
    if parent is None:
        return extended(name)
    name = os.fspath(name)
    if not valid_component(name):
        raise PermissionError(errno.EACCES, 'Invalid Windows path component')
    return os.path.join(parent.pin.checked(), name)


def open(path, flags, mode=0o600, *, dir_fd=None):
    name = _path(path, dir_fd)
    directory = bool(flags & O_DIRECTORY)
    access = 0x80000000 if not flags & os.O_WRONLY else 0
    if flags & (os.O_WRONLY | os.O_RDWR):
        access |= 0x40000000
    creation = 1 if flags & os.O_EXCL else 4 if flags & os.O_CREAT else 3
    # FILE_FLAG_BACKUP_SEMANTICS permits directory handles, no privileges
    # requested. OPEN_REPARSE_POINT examines the link, never its destination.
    attrs = 0x00200000 | (0x02000000 if directory else 0x80)
    share = 3 if directory else 7
    handle = _create(name, access, share, None, creation, attrs, None)
    if handle == _INVALID:
        raise c.WinError(c.get_last_error())
    try:
        values = (w.DWORD * 2)()
        if not _info(handle, 9, values, c.sizeof(values)):  # FileAttributeTagInfo
            raise c.WinError(c.get_last_error())
        if values[0] & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise PermissionError(errno.EACCES, 'Links and reparse points are not allowed')
        if directory != bool(values[0] & stat.FILE_ATTRIBUTE_DIRECTORY):
            if directory:
                raise NotADirectoryError(errno.ENOTDIR, 'Expected directory')
            raise IsADirectoryError(errno.EISDIR, 'Expected file')
        if directory:
            pin = _Pin(handle, name, dir_fd.pin if dir_fd else None)
            handle = None
            pin.checked()
            return _Directory(pin)
        fd = msvcrt.open_osfhandle(handle, os.O_BINARY | (flags & (os.O_WRONLY | os.O_RDWR | os.O_APPEND)))
        handle = None
        try:
            if flags & os.O_TRUNC:
                os.ftruncate(fd, 0)
            return fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        if handle is not None:
            _close(handle)


def close(fd):
    if isinstance(fd, _Directory):
        fd.pin = None
    else:
        os.close(fd)


def dup(fd):
    return _Directory(fd.pin) if isinstance(fd, _Directory) else os.dup(fd)


def fstat(fd):
    return os.stat(fd.pin.checked(), follow_symlinks=False) if isinstance(fd, _Directory) else os.fstat(fd)


def fchmod(fd, mode):
    # Temp files keep the directory's inherited NTFS ACL. Windows chmod
    # only toggles FILE_ATTRIBUTE_READONLY, it cannot set Unix access bits.
    if not mode & 0o200:
        raise PermissionError(errno.EACCES, 'Cannot replace a read-only file')


def pread(fd, size, offset):
    # Workspace hands out a new, non-shared descriptor per read.
    os.lseek(fd, offset, os.SEEK_SET)
    return os.read(fd, size)


def scandir(fd):
    return os.scandir(fd.pin.checked())


def mkdir(name, mode=0o777, *, dir_fd=None):
    return os.mkdir(_path(name, dir_fd), mode)


def unlink(name, *, dir_fd=None):
    return os.unlink(_path(name, dir_fd))


def rename(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
    return os.rename(_path(src, src_dir_fd), _path(dst, dst_dir_fd))


def replace(src, dst, *, src_dir_fd=None, dst_dir_fd=None):
    return os.replace(_path(src, src_dir_fd), _path(dst, dst_dir_fd))


def link(src, dst, *, src_dir_fd=None, dst_dir_fd=None, follow_symlinks=False):
    if follow_symlinks:
        raise ValueError('Link traversal is unsupported')
    source = _path(src, src_dir_fd)
    if os.lstat(source).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise PermissionError(errno.EACCES, 'Link traversal refused')
    return os.link(source, _path(dst, dst_dir_fd))
