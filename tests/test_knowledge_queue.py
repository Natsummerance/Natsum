"""Concurrent imports, bounded job history and terminal failures."""
import base64
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend/natsum-service"))
from knowledge import library, tools
from service import Workspace


class QueueRepros(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory(prefix="natsum-intake-probe-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.enterContext(patch.dict(os.environ, NATSUM_RETRIEVAL_SOCKET=str(self.root / "no-socket")))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline test")))
        fake = SimpleNamespace(name=None, worker=SimpleNamespace(idle=lambda: None), close=lambda: None)
        self.enterContext(patch.object(library, "Engines", return_value=fake))
        self.folder = self.root / "work" / "folder"
        self.folder.mkdir(parents=True)
        (self.folder / "00.txt").write_text("雾中远处的灯塔。", encoding="utf-8")
        self.ws = Workspace(str(self.folder.parent))
        self.addCleanup(self.ws.close)
        self.lib = library.Library(self.root)
        self.addCleanup(self.lib.close)
        self.book = self.lib.store.create("隔离测试")["id"]

    def call(self, op, **params):
        return self.lib.call(self.ws, dict(op=op, **params))

    def one(self):
        return self.lib.submit(self.book, {"paths": ["folder/00.txt"]}, self.ws)

    def upload(self):
        raw = "海雾中的泊位。".encode()
        token = self.call("beginUpload", book=self.book, name="泊位.txt", size=len(raw))["upload"]
        self.call("appendUpload", upload=token, offset=0, data=base64.b64encode(raw).decode())
        return token

    def test_running_visible_and_new_receipt_survives_40_waiters(self):
        entered, release, checked = (threading.Event() for _ in range(3))
        real = self.lib._collect

        def delayed(job):
            if not entered.is_set():
                entered.set()
                release.wait(4)
            else:
                checked.wait(4)
            return real(job)

        with patch.object(self.lib, "_collect", new=delayed):
            try:
                first = self.one()
                self.assertTrue(entered.wait(2))
                backlog = [self.one() for _ in range(40)]
                jobs = self.call("list", book=self.book)["jobs"]
                with self.subTest("visible"):
                    self.assertIn(first.id, {r["id"] for r in jobs if r["state"] == "running"})
                release.set()
                self.assertTrue(first.finished.wait(10))
                with self.subTest("retained"):
                    self.assertEqual(self.lib.job(first.id)["state"], "completed")
                checked.set()
                self.assertTrue(backlog[-1].finished.wait(12))
            finally:
                release.set()
                checked.set()

    def test_cancel_waiting_upload_releases_token(self):
        entered, release = threading.Event(), threading.Event()
        real = self.lib._collect

        def delayed(job):
            entered.set()
            release.wait(4)
            return real(job)

        with patch.object(self.lib, "_collect", new=delayed):
            try:
                first = self.one()
                self.assertTrue(entered.wait(2))
                token = self.upload()
                jid = self.call("endUpload", upload=token)["job"]
                waiting = self.lib.jobs[jid]
                self.call("cancel", job=jid)
                release.set()
                self.assertTrue(first.finished.wait(10))
                self.assertTrue(waiting.finished.wait(10))
                self.assertEqual(self.lib.job(jid)["state"], "cancelled")
                self.assertFalse((self.lib.store.staging / token).exists())
                self.assertEqual(len(self.lib.store.list(self.book)["sources"]), 1)
            finally:
                release.set()

    def test_unlink_denied_does_not_kill_worker(self):
        token = self.upload()
        target = self.lib.store.staging / token
        original = Path.unlink
        uncaught = []
        attempted = threading.Event()

        def denied(path, *a, **kw):
            if path == target:
                attempted.set()
                raise PermissionError("synthetic sharing violation")
            return original(path, *a, **kw)

        with patch.object(Path, "unlink", new=denied), patch.object(
            threading, "excepthook", new=lambda exc: uncaught.append(exc.exc_type.__name__)
        ):
            jid = self.call("endUpload", upload=token)["job"]
            until = time.monotonic() + 2
            while self.lib.pending.unfinished_tasks and not uncaught and time.monotonic() < until:
                time.sleep(.01)
        self.assertTrue(attempted.is_set())
        self.assertEqual(uncaught, [])
        self.assertEqual(self.lib.pending.unfinished_tasks, 0)
        self.assertNotIn(self.lib.job(jid)["state"], ("waiting", "running"))
        self.assertTrue(self.one().finished.wait(10))

    def check_final_write(self, permanent):
        real = self.lib._save
        attempts = []

        def fail_final(job):
            if job.state not in ("waiting", "running"):
                attempts.append(job.state)
                if permanent or len(attempts) == 1:
                    raise sqlite3.OperationalError("database is locked")
            return real(job)

        with patch.object(self.lib, "_save", side_effect=fail_final):
            job = self.one()
            self.assertTrue(job.finished.wait(12), "terminal write blocked intake")
            self.assertTrue(attempts)
            self.assertEqual(len(self.lib.store.list(self.book)["sources"]), 1)
            receipt = self.lib.job(job.id)
            self.assertNotIn(receipt["state"], ("waiting", "running"))
            if not permanent:
                self.assertEqual(receipt["state"], "completed")

    def test_transient_final_save(self):
        self.check_final_write(False)

    def test_persistent_final_save_is_not_a_ghost_job(self):
        self.check_final_write(True)

    def test_medium_folder_tool_pagination(self):
        for i in range(1, 43):
            (self.folder / f"{i:02d}.txt").write_text(f"浅滩的泊位编号 {i}。", encoding="utf-8")
        for i in range(26):
            (self.folder / f"copy{i:02d}.txt").write_bytes((self.folder / "00.txt").read_bytes())
        for i in range(15):
            (self.folder / f"bad{i:02d}.docx").write_bytes(b"invalid document")
        job = self.lib.submit(self.book, {"paths": ["folder"]}, self.ws)
        self.assertTrue(job.finished.wait(30))
        counts = dict(items=0, errors=0, duplicates=0)
        offset = 0
        for _ in range(90):
            info = self.lib.job(job.id, book=self.book, offset=offset)
            result = tools.progress(info, self.lib.store, self.book, None, SimpleNamespace(knowledge_created=None))
            for key in counts:
                counts[key] += len(result[key])
            if "nextOffset" not in result:
                break
            self.assertGreater(result["nextOffset"], offset)
            offset = result["nextOffset"]
        self.assertEqual(counts, dict(items=43, errors=15, duplicates=26))

    def test_receipt_header_and_rows_share_read_snapshot(self):
        job = library.Job(self.book, {})
        job.total, job.state, job.detail["paged"] = 560, "running", True
        self.lib._save(job)
        read = library._receipt_page

        def concurrent_checkpoint(db, info, offset):
            for i in range(32):
                job.record(item={"title": str(i)})
            self.lib._save(job)
            return read(db, info, offset)

        with patch.object(library, "_receipt_page", new=concurrent_checkpoint):
            receipt = self.lib.job(job.id)
        self.assertLessEqual(len(receipt["detail"]["items"]), receipt["done"])
        self.assertEqual(self.lib.job(job.id)["done"], 32)


if __name__ == "__main__":
    unittest.main()
