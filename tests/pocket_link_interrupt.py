"""Opt-in link interruption for one disposable integrated Pocket client.

Pass only its encrypted site connection through a loopback socket. The test
can hang up and restore that socket without changing macOS networking, killing
a desktop, re-pairing a device, or touching any other user's traffic.
"""
from contextlib import contextmanager
import os
from pathlib import Path
import select
import shlex
import socket
import socketserver
import threading
import time
from unittest.mock import patch

SITE = 'ai.iphone5.cn'


class Link(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self):
        super().__init__(('127.0.0.1', 0), Wire)
        self.online = threading.Event()
        self.online.set()
        self.disconnected = threading.Event()
        self.opened = 0

    def disconnect(self):
        previous = self.opened
        if not previous:
            raise RuntimeError('no device transport')
        self.disconnected.clear()
        self.online.clear()
        try:
            if not self.disconnected.wait(10):
                raise RuntimeError('no link to hang up')
            time.sleep(3)
        finally:
            self.online.set()
        return previous


class Wire(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.request
        client.settimeout(10)
        try:
            header = bytearray()
            while not header.endswith(b'\r\n\r\n') and len(header) < 4096:
                part = client.recv(1)
                if not part:
                    return
                header.extend(part)
            if header.split(b'\r\n', 1)[0] not in (
                    b'CONNECT ai.iphone5.cn:443 HTTP/1.1', b'CONNECT ai.iphone5.cn:443 HTTP/1.0'):
                return
            if not self.server.online.is_set():
                client.sendall(b'HTTP/1.1 503 Offline\r\nContent-Length: 0\r\n\r\n')
                return
            with socket.create_connection((SITE, 443), 12) as upstream:
                client.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
                self.server.opened += 1
                try:
                    while self.server.online.is_set():
                        for src in select.select([client, upstream], [], [], .25)[0]:
                            data = src.recv(65536)
                            if not data:
                                return
                            (client if src is upstream else upstream).sendall(data)
                finally:
                    self.server.disconnected.set()
        except OSError:
            return


@contextmanager
def interruptible_link(state, binary):
    if os.environ.get('NATSUM_PUBLIC_MEMBERS') != '1' or not Path(binary).is_file():
        raise RuntimeError('test transport not enabled')
    with Link() as link:
        worker = threading.Thread(target=link.serve_forever, daemon=True)
        worker.start()
        wrapper = state/'owned-client'
        # Affect this isolated child only. Node performs TLS verification.
        with wrapper.open('x') as f:
            f.write('#!/bin/sh\nset -eu\n')
            f.write('export HTTPS_PROXY=http://127.0.0.1:'+str(link.server_address[1])+' NO_PROXY=localhost,127.0.0.1\n')
            f.write('exec '+shlex.quote(str(binary))+' --use-env-proxy "$@"\n')
        wrapper.chmod(0o700)
        try:
            with patch('remote.node_executable',return_value=str(wrapper)):
                yield link
        finally:
            link.online.clear()
            link.shutdown()
            worker.join()
