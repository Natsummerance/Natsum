"""Hold the original Host worktree gate before preparing native resources."""
from contextlib import contextmanager
import logging


class Admission:
    def __init__(self, worker, token):
        self.worker, self.token = worker, token

    def close(self):
        token, self.token = self.token, None
        if token is None:
            return
        try:
            self.worker.worktree_call('end', {'token': token})
        except Exception:
            # The native operation has already reached its decision. A failed
            # transport cleanup must not rewrite that outcome or resend it.
            logging.getLogger('natsum.services').warning('Worktree admission release was not acknowledged')


def begin(server, session_id, *, cwd=None):
    if not isinstance(session_id, str) or not session_id or not server.data_root:
        return None
    from provider_models import provider_worker
    worker = provider_worker(server)
    token = worker.worktree_call('begin', {'sessionId': session_id,
        'workspacePath': server.workspace.root, 'cwd': cwd or server.workspace.root})
    return Admission(worker, token)


@contextmanager
def admit(server, session_id, *, cwd=None):
    admission = begin(server, session_id, cwd=cwd)
    try:
        yield
    finally:
        if admission is not None:
            admission.close()
