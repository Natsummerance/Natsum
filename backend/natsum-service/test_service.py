import http.client
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).parent
ORIGIN = "http://127.0.0.1:5188"


class FileServiceIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workspace_tmp = tempfile.TemporaryDirectory(prefix="natsum-workspace-")
        cls.outside_tmp = tempfile.TemporaryDirectory(prefix="natsum-outside-")
        cls.root = Path(cls.workspace_tmp.name).resolve()
        cls.outside = Path(cls.outside_tmp.name).resolve()
        (cls.root / "dir").mkdir()
        (cls.root / "dir" / "note.txt").write_text("你好 Natsum\n", encoding="utf-8")
        (cls.root / ".hidden").write_text("hidden", encoding="utf-8")
        (cls.root / "binary.bin").write_bytes(b"text\x00secret")
        (cls.root / "large.txt").write_bytes(b"x" * (512 * 1024 + 10))
        (cls.outside / "secret.txt").write_text("private sentinel", encoding="utf-8")
        os.symlink(cls.outside, cls.root / "escape-dir")
        os.symlink(cls.outside / "secret.txt", cls.root / "escape-file")
        os.symlink(cls.root / "dir" / "note.txt", cls.root / "inside-link")
        cls.process = subprocess.Popen(
            [sys.executable, str(HERE / "service.py"), "--workspace", str(cls.root), "--origin", ORIGIN, "--port", "0"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        ready = json.loads(cls.process.stdout.readline())
        cls.port = ready["port"]
        assert ready["host"] == "127.0.0.1" and ready["workspace"] == str(cls.root.resolve())

    @classmethod
    def tearDownClass(cls):
        cls.process.terminate()
        cls.process.communicate(timeout=5)
        cls.workspace_tmp.cleanup()
        cls.outside_tmp.cleanup()

    def request(self, endpoint, params=None, *, origin=ORIGIN, host=None, method="POST", extra_headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        headers = {"Content-Type": "application/json"}
        if origin is not None:
            headers["Origin"] = origin
        if host is not None:
            headers["Host"] = host
        if extra_headers:
            headers.update(extra_headers)
        connection.request(method, endpoint, json.dumps(params or {}).encode(), headers)
        response = connection.getresponse()
        body = response.read()
        response_headers = dict(response.getheaders())
        connection.close()
        return response.status, json.loads(body) if body else None, response_headers

    def test_real_directory_and_text_match_gloom_shapes(self):
        info_status, info, _ = self.request("/v1/workspace/info")
        self.assertEqual(info_status, 200)
        self.assertEqual({key: info["value"][key] for key in ("root", "omlxEnabled", "deeksuckEnabled", "historyEnabled")},
                         {"root": str(self.root), "omlxEnabled": False, "deeksuckEnabled": True, "historyEnabled": False})
        status, response, headers = self.request("/v1/files/readdir", {"path": str(self.root)})
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), ORIGIN)
        entries = response["value"]
        self.assertEqual([entry["name"] for entry in entries], ["dir", "binary.bin", "large.txt"])
        self.assertEqual(entries[0], {"name": "dir", "path": str(self.root / "dir"), "type": "directory", "isSymbolicLink": False})
        status, response, _ = self.request("/v1/files/read-text", {"path": str(self.root / "dir" / "note.txt")})
        self.assertEqual(status, 200)
        self.assertEqual(response["value"], {"path": str(self.root / "dir" / "note.txt"), "content": "你好 Natsum\n",
                         "offset": 0, "bytesRead": 14, "totalBytes": 14, "truncated": False, "isBinary": False})
        _, response, _ = self.request("/v1/files/readdir", {"path": ".", "includeHidden": True})
        self.assertIn(".hidden", [entry["name"] for entry in response["value"]])

    def test_traversal_symlink_escape_and_outside_absolute_path_are_denied(self):
        cases = ["../" + self.outside.name + "/secret.txt", str(self.outside / "secret.txt"),
                 "escape-file", "escape-dir/secret.txt", "inside-link", "dir/../../secret.txt"]
        for path in cases:
            with self.subTest(path=path):
                status, response, _ = self.request("/v1/files/read-text", {"path": path})
                self.assertEqual(status, 403)
                self.assertNotIn("private sentinel", json.dumps(response))
        status, _, _ = self.request("/v1/files/readdir", {"path": "escape-dir"})
        self.assertEqual(status, 403)

    def test_bounded_offsets_and_binary(self):
        _, response, _ = self.request("/v1/files/read-text", {"path": "large.txt", "length": 10**9})
        self.assertEqual(response["value"]["bytesRead"], 512 * 1024)
        self.assertTrue(response["value"]["truncated"])
        _, response, _ = self.request("/v1/files/read-text", {"path": "large.txt", "offset": 512 * 1024, "length": 20})
        self.assertEqual((response["value"]["bytesRead"], response["value"]["truncated"]), (10, False))
        _, response, _ = self.request("/v1/files/read-text", {"path": "binary.bin"})
        self.assertTrue(response["value"]["isBinary"])
        self.assertEqual(response["value"]["content"], "")
        status, _, _ = self.request("/v1/files/read-text", {"path": "large.txt", "offset": -1})
        self.assertEqual(status, 400)

    def test_origin_host_and_preflight_are_strict(self):
        for origin, host in [(None, None), ("http://evil.example", None), (ORIGIN, "evil.example")]:
            status, _, headers = self.request("/v1/files/readdir", {"path": "."}, origin=origin, host=host)
            self.assertEqual(status, 403)
            self.assertNotIn("Access-Control-Allow-Origin", headers)
        status, _, headers = self.request("/v1/files/readdir", method="OPTIONS", extra_headers={"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})
        self.assertEqual(status, 204)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), ORIGIN)
        status, _, _ = self.request("/v1/files/readdir", method="OPTIONS", extra_headers={"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization"})
        self.assertEqual(status, 403)

    def test_unknown_endpoint_and_bad_request_never_succeed(self):
        self.assertEqual(self.request("/v1/workspace/info", {"root": "/"})[0], 400)
        self.assertEqual(self.request("/v1/files/remove", {"path": "."})[0], 404)
        self.assertEqual(self.request("/v1/files/readdir", {"path": ".", "includeHidden": "yes"})[0], 400)
        self.assertEqual(self.request("/v1/files/read-text", {"path": "dir"})[0], 400)


if __name__ == "__main__":
    unittest.main()
