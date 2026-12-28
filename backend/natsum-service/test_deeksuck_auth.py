import http.client
import json
import tempfile
import threading
import unittest
from unittest.mock import patch,MagicMock
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from deeksuck_auth import DeekSuckBridge,AuthError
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
        if self.path=="/api/recharge":
            if self.headers.get("Cookie")!="deeksuck_session=synthetic-site-token" or not self.server.active:
                self.reply(401,{"error":{"code":"login_required","message":"请登录本站查看套餐"}});return
            if getattr(self.server,'plan_failure',False):
                self.reply(503,{"error":{"code":"plans_unavailable","message":"本站套餐暂时维护（合成）"}});return
            self.reply(200,{'tier':'pro50x','tier_label':'网站Pro50x','plans':[{'id':'pro50x','name':'网站套餐','amount_fen':2399,'credits':50000}],'orders':[]});return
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

    def test_site_plans_use_authenticated_website_and_preserve_its_error(self):
        _,_,header=self.request('login',{'username':'fixture-user','password':'synthetic-password'})
        parsed=SimpleCookie();parsed.load(header)
        cookie=f"natsum_deeksuck_session={parsed['natsum_deeksuck_session'].value}"
        def site(cookie=None):
            client=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
            client.request('POST','/v1/natsum/site',json.dumps({'method':'GET','path':'/api/recharge'}),{'Content-Type':'application/json','Origin':ORIGIN,'X-Natsum-Intent':'1',**({'Cookie':cookie} if cookie else {})})
            reply=client.getresponse();result=json.loads(reply.read());status=reply.status;client.close();return status,result
        # 登录成功会立即绑定 Pocket 远控，向本站发起 devices/register；
        # 本用例只关心套餐路径，因此仅统计 /api/recharge 调用。
        recharges=lambda:[call for call in self.fixture.calls if call[1]=='/api/recharge']
        before=len(recharges())
        self.assertEqual(site()[0],401);self.assertEqual(len(recharges()),before)
        status,value=site(cookie)
        self.assertEqual(status,200);self.assertEqual(value['value']['tier_label'],'网站Pro50x')
        self.assertEqual(recharges()[-1],('GET','/api/recharge'))
        self.fixture.plan_failure=True
        try:
            status,value=site(cookie)
            self.assertEqual((status,value['error']['message']),(503,'本站套餐暂时维护（合成）'))
        finally:self.fixture.plan_failure=False

    def test_anonymous_startup_never_waits_on_the_remote_account_service(self):
        with patch.object(self.bridge, '_request',side_effect=AssertionError('unexpected session fetch')):
            status,value,cookie=self.request('session',{})
        self.assertEqual(status,200)
        self.assertEqual(value,{'value':{'authenticated':False,'needsInitialization':False}})
        self.assertFalse(cookie)

    def test_public_metadata_retries_a_transport_failure_within_the_same_origin(self):
        target=dict(scheme='https',host='service.example',url='https://service.example',prefix='',port=443)
        bridge=DeekSuckBridge(8800)
        for path in ('/api/session','/api/harness/models'):
            first,second=MagicMock(),MagicMock()
            first.getresponse.side_effect=TimeoutError()
            second.getresponse.return_value.status=200
            second.getresponse.return_value.read.return_value=b'{}'
            second.getresponse.return_value.getheaders.return_value=[]
            with patch.object(bridge,'target',return_value=target) as resolve, \
                 patch('local_services.connection',side_effect=[first,second]) as connect:
                self.assertEqual(bridge._request('GET',path),({},None))
                resolve.assert_called_once()
                self.assertEqual([call.args[0] for call in connect.call_args_list],[target,target])
                first.close.assert_called_once()
                second.close.assert_called_once()

    def test_gateway_status_is_preserved_for_plain_throttles_and_timeouts(self):
        for status,code in ((429,'account_rate_limited'),(502,'account_unavailable'),(504,'account_unavailable')):
            client=MagicMock()
            client.getresponse.return_value.status=status
            client.getresponse.return_value.read.return_value=b''
            with patch('local_services.connection',return_value=client):
                with self.assertRaises(AuthError) as raised:self.bridge._request('POST','/api/login',{})
                self.assertEqual((raised.exception.status,raised.exception.code),(status,code))
                client.request.assert_called_once()

    def test_public_login_and_device_registration_never_repeat_a_timed_out_post(self):
        target=dict(scheme='https',host='service.example',url='https://service.example',prefix='',port=443)
        bridge=DeekSuckBridge(8800)
        for path in ('/api/login','/api/register','/api/harness/devices/register'):
            client=MagicMock()
            client.getresponse.side_effect=TimeoutError()
            with patch.object(bridge,'target',return_value=target), \
                 patch('local_services.connection',return_value=client) as connect:
                with self.assertRaises(AuthError) as raised:bridge._request('POST',path,{})
                self.assertEqual(raised.exception.status,503)
                client.request.assert_called_once()
                self.assertGreater(connect.call_args.kwargs['timeout'],10)
                client.close.assert_called_once()

    def test_site_failure_does_not_start_embedded_replacement(self):
        client=MagicMock();client.connect.side_effect=ConnectionRefusedError()
        with patch('local_services.connection',return_value=client),patch('embedded_deeksuck.prepare') as embedded:
            with self.assertRaises(AuthError):self.bridge._request('GET','/api/recharge',site_cookie='synthetic-site-token')
            embedded.assert_not_called()


if __name__ == "__main__":
    unittest.main()
