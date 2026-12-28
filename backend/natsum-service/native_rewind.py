"""Revert only the exact UTF-8 edits observed at a native tool boundary."""
from __future__ import annotations

import hashlib
import os
import host_fs as fs
import stat
from contextlib import ExitStack,contextmanager
from pathlib import Path
from uuid import uuid4

from omlx import ModelError


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest() if value is not None else None


def reverse(current,edit):
    """A reverse diff is usable only if it reproduces the recorded before hash."""
    if edit['after']!=_digest(current):raise ValueError('external_modified')
    if edit['before'] is None:return None
    if edit['before']==_digest(''):return ''
    lines=(current or '').splitlines(keepends=True)
    for hunk in reversed(edit['patches']):
        start=hunk['newStart']-(1 if hunk['newLines'] else 0)
        source=[s[1:] for s in hunk['lines'] if s.startswith((' ','+'))]
        prior=[s[1:]+'\n' for s in hunk['lines'] if s.startswith((' ','-'))]
        if (start<0 or len(source)!=hunk['newLines'] or len(prior)!=hunk['oldLines']
                or [s.removesuffix('\n') for s in lines[start:start+len(source)]]!=source):
            raise ValueError('checkpoint_missing')
        lines[start:start+len(source)]=prior
    result=''.join(lines)
    for value in (result,result.removesuffix('\n')):
        if _digest(value)==edit['before']:return value
    raise ValueError('checkpoint_missing')


def _parent(stack,root,relative):
    parts=Path(relative).parts
    if not parts or Path(relative).is_absolute() or any(p in ('.','..','.git','.ssh','.gnupg') for p in parts):
        raise ValueError('file_read_failed')
    flags=os.O_RDONLY|fs.O_DIRECTORY|fs.O_NOFOLLOW
    parent=fs.open(root,flags)
    stack.callback(fs.close,parent)
    for segment in parts[:-1]:
        parent=fs.open(segment,flags,dir_fd=parent)
        stack.callback(fs.close,parent)
    return parent,parts[-1]


def _read(parent,name):
    try:
        fd=fs.open(name,os.O_RDONLY|fs.O_NOFOLLOW|fs.O_NONBLOCK,dir_fd=parent)
    except FileNotFoundError:return None,None
    with os.fdopen(fd,'rb') as file:
        meta=fs.fstat(fd)
        if not stat.S_ISREG(meta.st_mode) or meta.st_nlink!=1 or meta.st_size>512*1024:
            raise ValueError('unsupported_checkpoint')
        data=file.read(512*1024+1)
        if len(data)>512*1024 or b'\0' in data:raise ValueError('unsupported_checkpoint')
        return data.decode(),stat.S_IMODE(meta.st_mode)&0o777


def plan(root,turns):
    groups={}
    for turn in turns:
        if turn.get('filesReverted'):continue
        for tool in turn.get('tools') or []:
            for edit in tool.get('observedEdits') or []:
                groups.setdefault(edit['path'],[]).append((tool['name'],edit))
    safe=[];unsafe=[];changes=[]
    for path,operations in groups.items():
        item=dict(path=path,operationCount=len(operations),toolNames=list(dict.fromkeys(k for k,v in operations)))
        reason='file_read_failed'
        try:
            with ExitStack() as handles:
                parent,name=_parent(handles,root,path)
                current,mode=_read(parent,name)
            prior=current
            for _,edit in reversed(operations):
                if 'unsupported' in (edit['before'],edit['after']):raise ValueError('unsupported_checkpoint')
                prior=reverse(prior,edit)
            changes.append((path,current,prior,mode))
            safe.append(dict(**item,action='delete' if prior is None else 'restore'))
            continue
        except (OSError,UnicodeError,KeyError,TypeError):pass
        except ValueError as error:
            if str(error) in ('external_modified','unsupported_checkpoint','checkpoint_missing'):reason=str(error)
        unsafe.append(dict(**item,reason=reason))
    return dict(canApply=bool(safe) and not unsafe,safeFiles=safe,unsafeFiles=unsafe,ignoredFiles=[]),changes


def _swap(parent,name,expected,value,mode):
    # Capture the actual file atomically. A rename, a late edit or a new file
    # at the destination cannot be overwritten by a successful link().
    suffix=uuid4().hex
    backup='.natsum-rewind-old-'+suffix
    staged='.natsum-rewind-new-'+suffix
    moved=created=False
    try:
        if value is not None:
            fd=fs.open(staged,os.O_WRONLY|os.O_CREAT|os.O_EXCL|fs.O_NOFOLLOW,0o600,dir_fd=parent)
            created=True
            with os.fdopen(fd,'wb') as writer:
                writer.write(value.encode())
                fs.fchmod(fd,mode if mode is not None else 0o600)
                writer.flush();os.fsync(fd)
        if expected is not None:
            if _read(parent,name)[0]!=expected:raise ValueError('external_modified')
            fs.rename(name,backup,src_dir_fd=parent,dst_dir_fd=parent)
            moved=True
            if _read(parent,backup)[0]!=expected:raise ValueError('external_modified')
        elif _read(parent,name)[0] is not None:
            raise ValueError('external_modified')
        if created:fs.link(staged,name,src_dir_fd=parent,dst_dir_fd=parent,follow_symlinks=False)
    except BaseException:
        if moved:
            try:fs.link(backup,name,src_dir_fd=parent,dst_dir_fd=parent,follow_symlinks=False)
            except OSError as error:
                raise ModelError(409,'rewind_recovery_needed',f'文件同时被更改，原件已保留在同目录 {backup}') from error
            else:fs.unlink(backup,dir_fd=parent)
        raise
    else:
        if moved:fs.unlink(backup,dir_fd=parent)
    finally:
        if created:fs.unlink(staged,dir_fd=parent)


@contextmanager
def apply(root,changes):
    """Keep the original content until the history transaction commits."""
    with ExitStack() as handles:
        touched=[]
        try:
            for path,current,prior,mode in changes:
                parent,name=_parent(handles,root,path)
                _swap(parent,name,current,prior,mode)
                touched.append((parent,name,prior,current,mode))
            yield
        except BaseException as error:
            incomplete=[]
            for args in reversed(touched):
                try:_swap(*args)
                except (OSError,ValueError,ModelError):incomplete.append(args[1])
            if incomplete:raise ModelError(409,'rewind_recovery_needed','文件已再次更改，请检查：'+'、'.join(incomplete)) from error
            if isinstance(error,(OSError,ValueError)):
                raise ModelError(409,'file_conflict','文件已更改或不可写，请重新预览') from error
            raise

