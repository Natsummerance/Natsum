"""Correlate concurrent native service calls without blocking event delivery."""
import json
import subprocess
import threading
from history import LocalWorker
from omlx import ModelError


class ServiceWorker(LocalWorker):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.state_lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.pending = {}
        self.closing = False
        self.broken = False
        self.reader = threading.Thread(target=self._read_responses, daemon=True)
        self.reader.start()

    def _fail(self, message):
        with self.state_lock:
            rows = list(self.pending.values())
            self.pending.clear()
        for row in rows:
            row['error'] = ModelError(503, 'worker_unavailable', message)
            row['ready'].set()

    def _read_responses(self):
        try:
            for line in self.process.stdout:
                response = json.loads(line)
                with self.state_lock:
                    row = self.pending.pop(response.get('id'), None)
                if row is not None:
                    row['response'] = response
                    row['ready'].set()
        except (OSError, ValueError):
            pass
        finally:
            with self.state_lock:
                self.broken = True
            self._fail('本地服务连接已结束；没有重发操作')

    def exchange(self, request):
        key = request['id']
        row = {'ready': threading.Event()}
        with self.state_lock:
            if self.closing or self.broken or self.process.poll() is not None:
                raise ModelError(503, 'worker_unavailable', '本地服务进程不可用')
            if key in self.pending:
                raise ModelError(409, 'duplicate_request', '服务请求标识重复')
            self.pending[key] = row
        try:
            with self.write_lock:
                self.process.stdin.write(json.dumps(request, ensure_ascii=True) + '\n')
                self.process.stdin.flush()
        except (OSError, ValueError) as error:
            with self.state_lock:
                self.pending.pop(key, None)
            raise ModelError(503, 'worker_unavailable', '本地服务发送失败；没有重发操作') from error
        # Native methods retain their own timeout/cancellation semantics. A long
        # git operation must not kill the shared PTY/file-watcher service host.
        row['ready'].wait()
        if 'error' in row:
            raise row['error']
        response = row['response']
        if not response.get('ok'):
            error = response.get('error', {})
            # Preserve mode conflicts through the original session/task RPC
            # bridge so the composer can reload state instead of retrying.
            status = 409 if error.get('code') in ('unsupported_plan', 'queued_plan_unavailable',
                                                   'stale_mode', 'route_unavailable') else 400
            failure=ModelError(status,error.get('code','local_service_error'),
                               str(error.get('message','本地服务未完成')))
            if error.get('details') is not None:failure.data=error['details']
            raise failure
        return response.get('value')

    def close(self):
        with self.state_lock:
            if self.closing:
                return
            self.closing = True
        self._fail('本地服务正在退出；没有重发操作')
        with self.write_lock:
            if self.process.stdin and not self.process.stdin.closed:
                self.process.stdin.close()
        try:
            self.process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.process.terminate()
            self.process.wait(timeout=3)
        self.reader.join(timeout=1)
        self.process.stdout.close()
