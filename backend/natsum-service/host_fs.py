"""No-follow file operations for Natsum's workspace and private state.

POSIX retains openat/dir_fd. Windows' Python APIs don't expose dir_fd, so
keep a handle to every traversed directory without FILE_SHARE_DELETE, reject
reparse points on the opened handle, and accept only a single literal name
at each step. These functions never turn a web-supplied path into a shell.
"""
import os
from pathlib import Path
import stat as _stat

from host_platform import WINDOWS

if not WINDOWS:
    from os import (O_CLOEXEC, O_DIRECTORY, O_NOFOLLOW, O_NONBLOCK, close, dup,
                    fchmod, fstat, link, mkdir, open, pread, rename, replace,
                    scandir, unlink)
else:
    from win_files import (O_CLOEXEC, O_DIRECTORY, O_NOFOLLOW, O_NONBLOCK, close,
                           dup, fchmod, fstat, link, mkdir, open, pread, rename,
                           replace, scandir, unlink, valid_component)


def is_link(entry):
    return entry.is_symlink() or (WINDOWS and bool(
        entry.stat(follow_symlinks=False).st_file_attributes & _stat.FILE_ATTRIBUTE_REPARSE_POINT))


def private_file(path):
    path = Path(path)
    info = path.lstat()
    if not _stat.S_ISREG(info.st_mode):
        return False
    if not WINDOWS:
        return not info.st_mode & 0o077
    # The desktop creates this directory with CPython 3.13's owner-only DACL.
    # On Windows st_mode synthesizes 0666 even for a file private to the user.
    root = Path(os.environ.get('NATSUM_DATA_ROOT') or path.parent)
    return (not info.st_file_attributes & _stat.FILE_ATTRIBUTE_REPARSE_POINT
            and path.resolve(strict=True).is_relative_to(root.resolve(strict=True))
            and not root.is_symlink() and not root.is_junction())


def regular_file_at(root_fd, path):
    """Check each component, including intermediate directories in Git paths."""
    fd = dup(root_fd)
    try:
        parts = path.split('/')
        if any(part in ('', '.', '..') or '\\' in part for part in parts):
            return False
        for part in parts[:-1]:
            child = open(part, os.O_RDONLY | O_DIRECTORY | O_NOFOLLOW, dir_fd=fd)
            close(fd)
            fd = child
        handle = open(parts[-1], os.O_RDONLY | O_NOFOLLOW | O_NONBLOCK, dir_fd=fd)
        try:
            return _stat.S_ISREG(fstat(handle).st_mode)
        finally:
            close(handle)
    finally:
        close(fd)
