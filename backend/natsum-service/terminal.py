"""Interactive local terminal. No shell is started until explicit UI activation."""
from __future__ import annotations

import codecs
import errno
import json
import os
from pathlib import Path
import secrets
import signal
import struct
import subprocess
import sys
if os.name != 'nt':
    import fcntl
    import termios
import threading
import time

from omlx import ModelError

AVAILABLE = sys.platform == "darwin" and Path("/usr/bin/sandbox-exec").is_file()
# Keep the user's shell profile, credentials, history, other projects, and network out of the PTY.
COMMANDS = ("/bin/bash", "/bin/cat", "/bin/ls", "/bin/pwd", "/bin/date", "/bin/echo",
            "/usr/bin/head", "/usr/bin/tail", "/usr/bin/wc", "/usr/bin/grep", "/usr/bin/sort",
            "/usr/bin/cut", "/usr/bin/tr", "/usr/bin/uniq", "/usr/bin/sed", "/usr/bin/diff",
            "/usr/bin/du", "/usr/bin/stat", "/usr/bin/printf", "/usr/bin/find", "/usr/bin/clear")


def policy(tty):
    commands = " ".join('(literal ' + json.dumps(c) + ')' for c in COMMANDS)
    return f"""(version 1)
(deny default)
(import "system.sb")
(allow file-map-executable (subpath "/bin") (subpath "/usr/bin"))
(allow process-fork)
(allow process-exec {commands})
(allow sysctl-read)
(allow signal (target self))
(allow file-read* (subpath (param "WORKSPACE"))
       (subpath "/usr/lib") (subpath "/usr/share") (subpath "/System/Library")
       (subpath "/usr/bin") (subpath "/bin")
       (literal "/dev/null") (literal "/dev/tty") (literal {json.dumps(tty)}))
(allow file-write-data file-ioctl (literal "/dev/null") (literal "/dev/tty") (literal {json.dumps(tty)}))
(allow file-read-metadata (literal "/") (literal "/dev") (literal "/usr"))
"""


def resize(fd, params):
    cols, rows = params.get("cols"), params.get("rows")
    if type(cols) is not int or type(rows) is not int or not 1 <= cols <= 1000 or not 1 <= rows <= 500:
        raise ModelError(400, "invalid_terminal_size", "终端尺寸无效")
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))


class Session:
    def __init__(self, root, params):
        self.last = time.monotonic()
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        master, slave = os.openpty()
        try:
            resize(slave, params)
            os.set_blocking(master, False)
            # Acquire the controlling terminal in a fresh, single-threaded child, never via preexec_fn.
            setup = ("import os,fcntl,termios,sys,resource;"
                     "fcntl.ioctl(0,termios.TIOCSCTTY,0);"
                     "resource.setrlimit(resource.RLIMIT_CPU,(60,65));"
                     "resource.setrlimit(resource.RLIMIT_NOFILE,(96,96));"
                     "os.execv(sys.argv[1],sys.argv[1:])")
            self.proc = subprocess.Popen(
                [sys.executable, "-I", "-S", "-c", setup, "/usr/bin/sandbox-exec", "-D", "WORKSPACE=" + root,
                 "-p", policy(os.ttyname(slave)), "/bin/bash", "--noprofile", "--norc", "-ri"],
                cwd=root, env={"BASH_SILENCE_DEPRECATION_WARNING": "1", "HOME": "/var/empty", "HISTFILE": "/dev/null", "PS1": "Natsum % ",
                               "TERM": "xterm-256color", "PATH": "/bin:/usr/bin", "LANG": "en_US.UTF-8"},
                stdin=slave, stdout=slave, stderr=slave, start_new_session=True, close_fds=True)
            self.fd = master
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)

    def drain(self):
        chunks = []
        for _ in range(16):
            try:
                block = os.read(self.fd, 4096)
            except BlockingIOError:
                break
            except OSError as exc:
                if exc.errno != errno.EIO:
                    raise
                block = b""
            if not block:
                return self.decoder.decode(b"".join(chunks), final=True), True
            chunks.append(block)
        return self.decoder.decode(b"".join(chunks)), False

    def close(self):
        os.close(self.fd)  # PTY hangup also reaches its foreground process group.
        try:
            self.proc.wait(timeout=0.3)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()


class Terminals:
    def __init__(self, root):
        self.root = root
        self.sessions = {}
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.monitor = None

    def reap(self):
        while not self.stopped.wait(10):
            with self.lock:
                for key, session in list(self.sessions.items()):
                    if time.monotonic() - session.last > 60:
                        self.sessions.pop(key).close()

    def close_all(self):
        with self.lock:
            while self.sessions:
                self.sessions.popitem()[1].close()

    def close(self):
        self.stopped.set()
        self.close_all()

    def call(self, params):
        if not AVAILABLE:
            raise ModelError(503, "terminal_unavailable", "本机只读沙盒不可用")
        op, key = params.get("op"), params.get("id")
        fields = {"start": {"cols", "rows"}, "resize": {"id", "cols", "rows"},
                  "input": {"id", "data"}, "poll": {"id"}, "close": {"id"}}
        if not isinstance(op, str) or op not in fields or set(params) != {"op"} | fields[op]:
            raise ModelError(400, "invalid_terminal", "终端参数无效")
        with self.lock:
            if op == "start":
                if len(self.sessions) >= 4:
                    raise ModelError(409, "terminal_busy", "已达到当前工作区终端数量上限")
                key = secrets.token_urlsafe(24)
                self.sessions[key] = Session(self.root, params)
                if self.monitor is None:
                    self.monitor = threading.Thread(target=self.reap, daemon=True)
                    self.monitor.start()
            if not isinstance(key, str) or key not in self.sessions:
                raise ModelError(404, "terminal_expired", "终端已关闭")
            session = self.sessions[key]
            session.last = time.monotonic()
            if op == "close":
                self.sessions.pop(key).close()
                return {"id": key, "data": "", "exited": True}
            if op == "resize":
                resize(session.fd, params)
            if op == "input":
                data = params["data"]
                if not isinstance(data, str) or len(data.encode()) > 4096:
                    raise ModelError(400, "terminal_input", "请分段粘贴，每段不超过 4 KiB")
                try:
                    buf = data.encode()
                    n = os.write(session.fd, buf)
                    if n != len(buf):
                        raise BlockingIOError()
                except BlockingIOError:
                    raise ModelError(409, "terminal_busy", "终端输入缓冲区已满，部分输入可能未送达")
            text, exited = session.drain()
            if exited:
                self.sessions.pop(key).close()
            return {"id": key, "data": text, "exited": exited}
