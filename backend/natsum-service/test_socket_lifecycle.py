import errno
import http.client
import json
import socket
import tempfile
import threading
import unittest

from service import Server, Workspace


class ServerSocketLifecycleTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory(prefix="natsum-socket-")
        self.workspace = Workspace(self.directory.name)
        self.addCleanup(self.directory.cleanup)
        self.addCleanup(self.workspace.close)

    def create_server(self, port=0):
        server = Server(port, self.workspace, "http://127.0.0.1:5188")
        self.addCleanup(server.server_close)
        return server

    def exchange(self, server):
        worker = threading.Thread(target=server.handle_request, daemon=True)
        worker.start()
        connection = http.client.HTTPConnection(*server.server_address, timeout=3)
        try:
            connection.request("POST", "/v1/workspace/info", b"{}", {
                "Origin": server.origin, "Content-Type": "application/json",
            })
            response = connection.getresponse()
            self.assertEqual(response.status, 200)
            self.assertEqual(json.loads(response.read())["value"]["root"], self.workspace.root)
        finally:
            connection.close()
            worker.join(timeout=3)
        self.assertFalse(worker.is_alive())

    def test_http_response_then_close_can_immediately_rebind_same_port(self):
        first = self.create_server()
        port = first.server_address[1]
        self.exchange(first)
        first.server_close()
        replacement = self.create_server(port)
        self.exchange(replacement)

    def test_active_listener_still_rejects_second_instance(self):
        first = self.create_server()
        with self.assertRaises(OSError) as raised:
            self.create_server(first.server_address[1])
        self.assertEqual(raised.exception.errno, errno.EADDRINUSE)
        self.exchange(first)
        if hasattr(socket, "SO_REUSEPORT"):
            self.assertEqual(first.socket.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT), 0)


if __name__ == "__main__":
    unittest.main()
