import http.client
import json
import tempfile
import threading
import unittest
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from deeksuck_auth import DeekSuckBridge
from service import Server, Workspace

ORIGIN = "http://127.0.0.1:5188"
USER = {"id": 42, "username": "fixture-user", "role": "member", "enabled": True, "credits": 17}


class FakeDeekSuck(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def reply(self, status, value, cookie=None):
        data = json.dumps(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self.server.calls.append(("GET", self.path))
        if self.path != "/api/session":
            self.reply(404, {"error": {"code": "not_found"}}); return
        if self.headers.get("Cookie") != "deeksuck_session=synthetic-site-token" or not self.server.active:
            self.reply(200, {"authenticated": False}); return
        self.reply(200, {"authenticated": True, "user": USER, "csrf_token": "synthetic_csrf_value"})

    def do_POST(self):
        self.server.calls.append(("POST", self.path))
        if self.headers.get("Origin") != f"http://127.0.0.1:{self.server.server_address[1]}":
            self.reply(403, {"error": {"code": "origin_rejected"}}); return
        payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        if self.path == "/api/login":
            if payload != {"username": "fixture-user", "password": "synthetic-password"}:
                self.reply(401, {"error": {"code": "invalid_credentials", "message": "denied"}}); return
            self.server.active = True
            self.reply(200, {"authenticated": True, "user": USER, "csrf_token": "synthetic_csrf_value"},
                       "deeksuck_session=synthetic-site-token; Path=/; HttpOnly; SameSite=Strict")
        elif self.path == "/api/register":
            if payload.get("invitation_code") != "fixture-invitation":
                self.reply(409, {"error": {"code": "registration_unknown"}}); return
            self.reply(200, {"success": True, "username": payload["username"]})
        elif self.path == "/api/logout":
            if self.headers.get("Cookie") != "deeksuck_session=synthetic-site-token" or self.headers.get("X-CSRF-Token") != "synthetic_csrf_value":
                self.reply(403, {"error": {"code": "csrf_rejected"}}); return
            self.server.active = False
            self.reply(200, {"success": True})
        else:
            self.reply(404, {"error": {"code": "not_found"}})


class DeekSuckIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix="natsum-auth-test-")
        cls.workspace = Workspace(str(Path(cls.temp.name).resolve()))
        cls.fixture = ThreadingHTTPServer(("127.0.0.1", 0), FakeDeekSuck)
        cls.fixture.active = True
        cls.fixture.calls = []
        cls.fixture_thread = threading.Thread(target=cls.fixture.serve_forever, daemon=True)
        cls.fixture_thread.start()
        cls.bridge = DeekSuckBridge(cls.fixture.server_address[1])
        cls.server = Server(0, cls.workspace, ORIGIN, deeksuck=cls.bridge)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown(); cls.server.server_close(); cls.thread.join()
        cls.fixture.shutdown(); cls.fixture.server_close(); cls.fixture_thread.join()
        cls.workspace.close(); cls.temp.cleanup()

    def request(self, action, payload, *, cookie=None, origin=ORIGIN, intent="1", host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=5)
        headers = {"Content-Type": "application/json", "Origin": origin}
        if intent is not None: headers["X-Natsum-Intent"] = intent
        if cookie: headers["Cookie"] = cookie
        if host: headers["Host"] = host
        conn.request("POST", "/v1/natsum/auth/" + action, json.dumps(payload).encode(), headers)
        response = conn.getresponse()
        raw = response.read(); result = json.loads(raw); cookie_value = response.getheader("Set-Cookie")
        status = response.status; conn.close()
        return status, result, cookie_value

    def test_existing_site_session_links_only_on_explicit_request(self):
        before = len(self.fixture.calls)
        self.assertEqual(len(self.fixture.calls), before)
        status, value, header = self.request("session", {}, cookie="deeksuck_session=synthetic-site-token")
        self.assertEqual(status, 200)
        self.assertEqual(value, {"value": {"authenticated": True, "user": {k: USER[k] for k in ("id", "username", "role", "enabled")}}})
        self.assertIn("HttpOnly", header); self.assertIn("SameSite=Strict", header)
        self.assertNotIn("synthetic-site-token", header)
        self.assertNotIn("synthetic_csrf_value", json.dumps(value))
        parsed = SimpleCookie(); parsed.load(header)
        local_cookie = f"natsum_deeksuck_session={parsed['natsum_deeksuck_session'].value}"
        status, again, new_header = self.request("session", {}, cookie=local_cookie)
        self.assertEqual((status, again, new_header), (200, value, None))

    def test_login_wrong_credentials_and_register(self):
        status, _, _ = self.request("login", {"username": "fixture-user", "password": "wrong"})
        self.assertEqual(status, 401)
        status, value, header = self.request("login", {"username": "fixture-user", "password": "synthetic-password"})
        self.assertEqual(status, 200)
        self.assertTrue(value["value"]["authenticated"])
        self.assertNotIn("synthetic-password", json.dumps(value))
        self.assertNotIn("synthetic-site-token", header)
        status, registered, _ = self.request("register", {"username": "new-user", "password": "synthetic-password", "invitation_code": "fixture-invitation"})
        self.assertEqual((status, registered), (200, {"value": {"success": True, "username": "new-user"}}))
        status, failure, _ = self.request("register", {"username": "new-user", "password": "synthetic-password", "invitation_code": "another-invitation"})
        self.assertEqual((status, failure["error"]["code"]), (409, "registration_unknown"))

    def test_logout_explicitly_uses_server_side_csrf_and_clears_natsum_cookie(self):
        self.fixture.active = True
        _, _, header = self.request("login", {"username": "fixture-user", "password": "synthetic-password"})
        parsed = SimpleCookie(); parsed.load(header)
        cookie = f"natsum_deeksuck_session={parsed['natsum_deeksuck_session'].value}"
        status, value, clear = self.request("logout", {}, cookie=cookie)
        self.assertEqual((status, value), (200, {"value": {"success": True}}))
        self.assertIn("Max-Age=0", clear)
        self.assertFalse(self.fixture.active)
        self.fixture.active = True

    def test_csrf_origin_and_host_are_rejected_before_site_calls(self):
        before = len(self.fixture.calls)
        for kwargs in ({"intent": None}, {"origin": "http://evil.example"}, {"host": "evil.example"}):
            status, _, _ = self.request("session", {}, cookie="deeksuck_session=synthetic-site-token", **kwargs)
            self.assertEqual(status, 403)
        self.assertEqual(len(self.fixture.calls), before)


if __name__ == "__main__":
    unittest.main()
