"""Install a verified download only after the original desktop has stopped."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

from update_agent import _bundle, _install, _installed_root, _version, APP


def wait_for_exit(pid,timeout=90):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
        try:os.kill(pid,0)
        except ProcessLookupError:return True
        time.sleep(.25)
    return False


def check_payload(path,sha,size):
    if path.resolve(strict=True)!=path or not re.fullmatch('[0-9a-f]{64}',sha):
        raise ValueError('Unexpected installer path')
    with path.open('rb') as f:
        info=os.fstat(f.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_uid!=os.getuid()
                or info.st_size!=size or hashlib.file_digest(f,'sha256').hexdigest()!=sha):
            raise ValueError('Invalid installation file')


def portable_identity(directory):
    res=directory/'resources'
    marker=res/'portable-linux'
    exe=directory/'natsum'
    if (directory.resolve()!=directory or directory.stat().st_uid!=os.getuid() or
            marker.resolve()!=marker or exe.resolve()!=exe or not os.access(exe,os.X_OK) or
            (directory/'chrome-sandbox').stat().st_mode & stat.S_ISUID):
        raise ValueError('Not an owned portable Natsum installation')
    version=marker.read_text().strip()
    _version(version)
    package=json.loads((res/'app/package.json').read_bytes())
    if package.get('name')!='natsum' or package.get('version')!=version:
        raise ValueError('Unexpected package')
    receipt=json.loads((res/'distribution.json').read_bytes())
    expected=set(receipt['files'])|{'resources/distribution.json'}
    # The portable application may live in a user-chosen folder. Never
    # overwrite user additions or follow links out of its owned tree.
    for path in directory.rglob('*'):
        rel=path.relative_to(directory).as_posix()
        if rel not in expected or not path.resolve().is_relative_to(directory):
            raise ValueError('Portable directory contains additional files')
    return version


def upgrade_portable(directory,root,archive,version):
    import fcntl
    previous=portable_identity(directory)
    if _version(previous)>=_version(version):return False
    with tempfile.TemporaryDirectory(dir=directory.parent,prefix='.natsum-install-') as temp:
        candidate=Path(temp)/'Natsum'
        with tarfile.open(archive,'r:gz') as payload:
            payload.extractall(temp,filter='data')
        if portable_identity(candidate)!=version:raise ValueError('Invalid candidate version')
        res=candidate/'resources'
        for name,suffix in [('core','zip'),('kernels','tgz')]:
            with (res/f'{name}.{suffix}').open('rb') as f:
                if hashlib.file_digest(f,'sha256').hexdigest()!=(res/(name+'.sha256')).read_text().split()[0]:
                    raise ValueError('Invalid runtime archive')
        with (root/'launcher.lock').open('a+') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            if portable_identity(directory)!=previous:return False
            record=root/'process.json'
            if record.is_file():
                state=json.loads(record.read_bytes())
                if any(isinstance(pid,int) and pid>1 and not wait_for_exit(pid,1)
                       for pid in (state.get('desktopPid'),state.get('pid'))):return False
            # Linux RENAME_EXCHANGE is atomic on supported local filesystems.
            exchange=ctypes.CDLL(None,use_errno=True).renameat2
            def swap():
                if exchange(-100,os.fsencode(directory),-100,os.fsencode(candidate),2):
                    raise OSError(ctypes.get_errno(),'Could not replace portable app')
            swap()
            try:
                if portable_identity(directory)!=version:raise ValueError('Incomplete update')
            except BaseException:
                swap()
                raise
    return True


def apply(resources,data,name,version,sha,size,pid,restart):
    res,root=Path(resources),Path(data)
    mac=sys.platform=='darwin'
    if sys.platform not in ('darwin','linux') or os.getuid()==0:return
    if (res.resolve()!=res or root.resolve()!=root or root.stat().st_uid!=os.getuid() or
            Path(sys.executable).resolve()!=res/'python/bin/python3.13' or
            Path(__file__)!=res/'core.zip/backend/natsum-service/install_cached.py'):
        return
    if mac and (root!=_installed_root() or res!=APP/'Contents/Resources'):return
    _version(version)
    if mac:
        suffix='macOS-'+('arm64' if os.uname().machine=='arm64' else 'x64')+'.dmg'
    else:
        suffix='linux-amd64.tar.gz'
    if name!='Natsum-'+version+'-'+suffix or int(pid)<=1 or not wait_for_exit(int(pid)):return
    path=root/'updates/installers'/name
    try:
        check_payload(path,sha,int(size))
        if mac:
            previous=_bundle(APP)
            updated=_version(version)>_version(previous[0]) and _install(root,path,version,previous)
        else:
            updated=upgrade_portable(res.parent,root,path,version)
        if updated:
            path.unlink(missing_ok=True)
    finally:
        if restart=='1':
            command=['/usr/bin/open',str(APP)] if mac else [str(res.parent/'natsum')]
            subprocess.Popen(command,cwd=Path.home(),stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL,start_new_session=True)
