"""Own DSH's revocable ACL grants separately from kill-on-close worker Jobs."""
import json
import os
from pathlib import Path
import subprocess
import threading
import warnings

import host_process
from host_platform import node_executable


_runner = Path(__file__).resolve().parents[1]/'natsum-dsh'/'sandbox-runner.mjs'
_lock = threading.Lock()
_owner = None


class _Owner:
    def __init__(self, node):
        # No model keys, user requests, project cwd, or handles inherited by
        # the keeper. Closing its stdin (including service death) revokes all
        # outstanding grants, even if a worker Job was forcibly terminated.
        self.ids = set()
        verify = os.environ.get('NATSUM_REQUIRE_SANDBOX') == '1'
        self.proc = host_process.spawn(
            [node, str(_runner), 'owner'], cwd=_runner.parent,
            env={'NATSUM_ACL_DIAGNOSTIC':'1'} if verify else {},
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=None if verify else subprocess.DEVNULL)

    def send(self, request):
        self.proc.stdin.write(json.dumps(request, separators=(',', ':')).encode('ascii')+b'\n')
        self.proc.stdin.flush()
        if not host_process.readable(self.proc.stdout, 90):
            raise TimeoutError('Timed out waiting for the native sandbox')
        value = self.proc.stdout.readline(32).strip()
        if value not in (b'ok', b'unsupported'):
            raise OSError('Native sandbox owner closed')
        return value == b'ok'

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            # Do not interrupt cleanup of a directory with many descendants.
            pass
        self.proc.stdout.close()


def acl_launcher(roots, temporary, env, leases):
    """Acquire a fresh capability for this process, never a reusable user grant."""
    global _owner
    try:
        node = node_executable(path=env.get('PATH'))
    except FileNotFoundError:
        return None
    if not _runner.is_file():
        return None
    key = str(temporary)
    request = dict(id=key, roots=[str(root) for root in roots])
    with _lock:
        try:
            if _owner is None or _owner.proc.poll() is not None:
                _owner = _Owner(node)
            if key in _owner.ids:
                raise ValueError('Native sandbox requires a fresh private directory')
            if not _owner.send(request):
                if not _owner.ids:
                    _owner.close()
                    _owner = None
                return None
            _owner.ids.add(key)
            leases.append((_owner, key))
        except OSError:
            if _owner:
                _owner.close()
                _owner = None
            return None
    return [node, str(_runner), 'run', json.dumps(request, separators=(',', ':'))]


def release(leases):
    global _owner
    with _lock:
        while leases:
            owner, key = leases.pop()
            owner.ids.discard(key)
            if owner is not _owner:
                continue
            try:
                if not owner.send(dict(close=key)):
                    raise OSError('Native sandbox cleanup failed')
            except OSError:
                warnings.warn('The native ACL grant could not be cleanly released', RuntimeWarning)
            if not owner.ids:
                owner.close()
                _owner = None
