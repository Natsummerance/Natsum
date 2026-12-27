"""Local-mode conversation organization: history stays the source of truth.

`restoreList()` in frontend/gloom-app/packages/web/src/natsum-chat.ts pages
`history op=list` and then reads `tasks.listTaskMetas` for the organization
flags (title, pin, archive, delete, unread). Either call throwing puts the whole
restore in its catch, which is how a workspace ends up reporting "no saved
conversations" after a restart. These tests pin the local contract the Python
server and the Node task worker must both honour.

Every test runs against a disposable directory, SQLite database and loopback
server. No model, kernel, credential or user workspace is loaded.
"""
from __future__ import annotations

import http.client
import json
import re
import socket
from contextlib import closing
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from history import History
from service import LOCAL_CONVERSATION_METHODS, Server, Workspace


ROOT = Path(__file__).resolve().parents[1]
WORKER = ROOT / "natsum-core/src/local-tasks.mjs"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def turn(turn_id: str, text: str = "synthetic question", answer: str = "synthetic answer", started: int = 1000):
    return {"id": turn_id, "text": text, "answer": answer, "reasoning": "", "model": "synthetic-model",
            "effort": "high", "started": started, "ended": started + 100, "state": "completedSuccess"}


def restore(saved_page, metadata):
    """Mirror restoreList(): merge metas over history summaries, then hide removed.

    frontend/gloom-app/packages/web/src/natsum-chat.ts keeps `saved` from
    `history op=list`, overlays each `{taskId, ...meta}` when a prior summary
    exists, and puts every `deleted` meta into `removed`. A conversation is
    listed only when neither of those hides it.
    """
    next_saved = {row["id"]: dict(row) for row in saved_page}
    removed = set()
    for meta in metadata:
        meta = dict(meta)
        task_id = meta.pop("taskId")
        prior = next_saved.get(task_id)
        if prior:
            next_saved[task_id] = {**prior, **meta}
        if meta.get("deleted"):
            removed.add(task_id)
    visible = {sid: row for sid, row in next_saved.items() if not (row.get("deleted") or sid in removed)}
    return visible, removed


class LocalTaskMetasTest(unittest.TestCase):
    """One workspace, one history database, one loopback server per test."""

    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="natsum-task-metas-")
        self.root = Path(self.temporary.name).resolve()
        (self.root / "work").mkdir()
        self.workspace = Workspace(str(self.root / "work"))
        port = free_port()
        self.origin = f"http://127.0.0.1:{port}"
        self.server = Server(port, self.workspace, self.origin, title_provider=lambda _: None)
        self.history = History(str(self.root / "private.sqlite"), self.workspace.root, None)
        self.server.history = self.history
        self.server.data_root = str(self.root / "owned-native-state")
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        # addCleanup runs last-registered-first, so register the teardown in the
        # reverse of the order it must run: stop serving, stop the Node workers,
        # close the server, then remove the disposable directory. Removing it
        # first would race the still-writing task index and history databases.
        self.addCleanup(self.temporary.cleanup)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self._close_workers)
        self.addCleanup(self.server.shutdown)

    def _close_workers(self):
        """History and the retained service host outlive server_close(); stop both.

        Their SQLite handles are still open while the disposable directory is
        removed, which makes cleanup racy rather than the code wrong.
        """
        self.history.close()
        worker = getattr(self.server, "local_features", None)
        if worker is not None:
            worker.close()

    # --- transport ---------------------------------------------------------
    def post(self, endpoint, body):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=60)
        connection.request("POST", endpoint, json.dumps(body, ensure_ascii=False).encode(), {
            "Origin": self.origin, "Content-Type": "application/json",
            "X-Natsum-Intent": "1", "Sec-Fetch-Site": "same-origin",
        })
        response = connection.getresponse()
        status, raw = response.status, response.read()
        connection.close()
        return status, json.loads(raw)

    def history_list(self):
        status, body = self.post("/v1/natsum/history", {"op": "list", "limit": 200, "offset": 0})
        self.assertEqual(status, 200, body)
        return body["value"]["sessions"]

    def append(self, session_id, turn_id, **fields):
        status, body = self.post("/v1/natsum/history",
                                 {"op": "append", "sessionId": session_id, "turn": turn(turn_id, **fields),
                                  "expectedTurnCount": 0})
        self.assertEqual(status, 200, body)

    def task(self, method, **params):
        return self.post("/v1/natsum/gloom", {"service": "tasks", "method": method,
                                              "args": [params], "executor": "auto"})

    def metas(self):
        status, body = self.post("/v1/natsum/gloom", {"service": "tasks", "method": "listTaskMetas",
                                                      "executor": "auto"})
        self.assertEqual(status, 200, body)
        self.assertIsInstance(body["value"], list)
        return body["value"]

    def listed(self, method):
        """The organization list surfaces the sidebar menu reads (pinned/archived)."""
        status, body = self.post("/v1/natsum/gloom", {"service": "tasks", "method": method,
                                                      "executor": "auto"})
        self.assertEqual(status, 200, body)
        return body["value"]

    def live(self):
        return {row["taskId"]: row for row in self.metas() if not row.get("deleted")}

    # --- contract ----------------------------------------------------------
    def test_empty_workspace_answers_an_empty_list_instead_of_throwing(self):
        """restoreList() must not take the catch branch on a first run."""
        self.assertEqual(self.history_list(), [])
        self.assertEqual(self.metas(), [])
        self.assertEqual(self.task("getTaskMeta", taskId="missing")[1]["value"], None)

    def test_appended_conversations_agree_between_history_and_task_metas(self):
        self.append("sess-one", "turn-one", text="first conversation")
        self.append("sess-two", "turn-two", text="second conversation")
        summaries = {row["id"]: row for row in self.history_list()}
        self.assertEqual(set(summaries), {"sess-one", "sess-two"})
        live = self.live()
        self.assertEqual(set(live), set(summaries), "every saved conversation needs organization metadata")
        for task_id, summary in summaries.items():
            self.assertEqual(live[task_id]["title"], summary["title"])
        visible, removed = restore(list(summaries.values()), self.metas())
        self.assertEqual(set(visible), {"sess-one", "sess-two"})
        self.assertEqual(removed, set())

    def test_index_accepts_submillisecond_history_without_rounding_its_revision(self):
        self.append("fractional", "owned-turn", started=1000.375)
        self.assertIn("fractional", self.live())
        index, = Path(self.server.data_root).rglob("tasks-index.sqlite")
        with closing(sqlite3.connect(index.as_uri()+"?mode=ro", uri=True)) as db:
            raw, created, updated = db.execute(
                "SELECT meta_json,cli_created_at,cli_updated_at FROM tasks WHERE task_id=?", ("fractional",)
            ).fetchone()
        meta=json.loads(raw)
        self.assertEqual((meta["mode"], meta["createdAt"], meta["updatedAt"]), ("guarded", 1000, 1100))
        self.assertEqual((created, updated), (1000, 1100))
        original, = self.history_list()
        self.assertEqual((original["createdAt"], original["updatedAt"]), (1000.375, 1100.375))

    def test_purged_conversation_does_not_resurface_as_a_saved_conversation(self):
        """history owns deletion; the derived index must not keep a ghost row."""
        self.append("sess-one", "turn-one")
        self.append("sess-two", "turn-two")
        summary = next(row for row in self.history_list() if row["id"] == "sess-one")
        status, body = self.post("/v1/natsum/history", {"op": "purge", "sessionId": "sess-one",
                                                        "expectedTurnCount": summary["turnCount"],
                                                        "expectedUpdatedAt": summary["updatedAt"]})
        self.assertEqual(status, 200, body)
        self.assertTrue(body["value"]["deleted"])
        summaries = {row["id"]: row for row in self.history_list()}
        self.assertEqual(set(summaries), {"sess-two"})
        self.assertEqual(set(self.live()), {"sess-two"}, "a purged conversation is not live metadata")
        visible, _ = restore(list(summaries.values()), self.metas())
        self.assertEqual(set(visible), {"sess-two"})

    def test_deleted_metadata_drives_the_frontend_removed_set(self):
        """deleteTask() must produce the `deleted` meta restoreList() hides on."""
        self.append("sess-one", "turn-one")
        self.append("sess-two", "turn-two")
        status, body = self.task("deleteTask", taskId="sess-two")
        self.assertEqual(status, 200, body)
        metadata = self.metas()
        deleted = {row["taskId"] for row in metadata if row.get("deleted")}
        self.assertEqual(deleted, {"sess-two"})
        self.assertEqual(set(self.live()), {"sess-one"})
        visible, removed = restore(self.history_list(), metadata)
        self.assertEqual(removed, {"sess-two"})
        self.assertEqual(set(visible), {"sess-one"}, "a deleted conversation leaves the restored list")

    def test_organization_flags_survive_a_restart_of_the_task_worker(self):
        """Pin, archive, unread and rename are index state, not history state."""
        self.append("sess-one", "turn-one", text="original title")
        self.assertEqual(self.task("renameTask", taskId="sess-one", title="renamed")[0], 200)
        self.assertEqual(self.task("setTaskPinned", taskId="sess-one", pinned=True)[0], 200)
        self.append("sess-two", "turn-two")
        self.assertEqual(self.task("archiveTask", taskId="sess-two")[0], 200)
        self.assertEqual(self.task("setTaskUnread", taskId="sess-two", unread=True)[0], 200)
        row = self.live()["sess-one"]
        self.assertEqual((row["title"], row["pinned"], row["archived"]), ("renamed", True, False))
        archived = self.live()["sess-two"]
        self.assertIsInstance(archived["unreadAt"], int)
        self.assertTrue(archived["archived"])
        # History still owns the conversation itself; the title follows the rename.
        summaries = {item["id"]: item for item in self.history_list()}
        self.assertEqual(summaries["sess-one"]["title"], "renamed")
        self.assertEqual(set(summaries), {"sess-one", "sess-two"})

    def test_organization_round_trips_through_the_service_lists(self):
        """Pin/archive/delete round-trip through the lists the sidebar menu reads.

        The three-dot menu drives tasks.setTaskPinned / archiveTask /
        previewArchivedTaskDeletion / permanentlyDeleteArchivedTask over the same
        service channel; each mutation must be visible on the matching list and
        the confirmed deletion must purge history with its turnCount CAS.
        """
        self.append("sess-one", "turn-one", text="first conversation")
        self.append("sess-two", "turn-two", text="second conversation")
        # Pin round-trip: listPinnedTasks mirrors setTaskPinned in both directions.
        self.assertEqual(self.task("setTaskPinned", taskId="sess-one", pinned=True)[0], 200)
        self.assertEqual([row["taskId"] for row in self.listed("listPinnedTasks")], ["sess-one"])
        self.assertEqual(self.task("setTaskPinned", taskId="sess-one", pinned=False)[0], 200)
        self.assertEqual(self.listed("listPinnedTasks"), [])
        # Archive round-trip: listArchivedTasks mirrors archiveTask/unarchiveTask.
        self.assertEqual(self.task("archiveTask", taskId="sess-two")[0], 200)
        self.assertEqual([row["taskId"] for row in self.listed("listArchivedTasks")], ["sess-two"])
        self.assertEqual(self.task("unarchiveTask", taskId="sess-two")[0], 200)
        self.assertEqual(self.listed("listArchivedTasks"), [])
        # Soft delete hides the conversation from live metadata; history keeps the turn.
        self.assertEqual(self.task("deleteTask", taskId="sess-two")[0], 200)
        self.assertEqual(set(self.live()), {"sess-one"})
        self.assertEqual({row["id"] for row in self.history_list()}, {"sess-one", "sess-two"})
        # Confirmed deletion: preview revision feeds execute; history loses the turn.
        self.assertEqual(self.task("archiveTask", taskId="sess-one")[0], 200)
        target = {"taskId": "sess-one", "workspacePath": self.workspace.root}
        status, body = self.post("/v1/natsum/gloom",
                                 {"service": "tasks", "method": "previewArchivedTaskDeletion",
                                  "args": [target], "executor": "auto"})
        self.assertEqual(status, 200, body)
        preview = body["value"]
        self.assertNotIn("blockedReason", preview)
        status, body = self.post("/v1/natsum/gloom",
                                 {"service": "tasks", "method": "permanentlyDeleteArchivedTask",
                                  "args": [{**target, "revision": preview["revision"],
                                            "operationId": "test-operation"}], "executor": "auto"})
        self.assertEqual(status, 200, body)
        self.assertEqual(body["value"]["status"], "deleted")
        self.assertEqual({row["id"] for row in self.history_list()}, {"sess-two"})
        self.assertEqual([row["taskId"] for row in self.listed("listArchivedTasks")], [])

    # --- routing -----------------------------------------------------------
    def test_conversation_methods_are_served_when_no_native_adapter_advertises_them(self):
        """service.py must fall through to the local worker, not fail the caller."""
        self.append("sess-one", "turn-one", text="still here")
        from native_services import NativeServices
        from omlx import ModelError
        advertised = NativeServices.describe("auto")["tasks"]
        original = NativeServices.__dict__["describe"].__func__
        without_organization = classmethod(lambda cls, executor="auto": {
            **original(executor),
            "tasks": [name for name in original(executor)["tasks"] if name not in LOCAL_CONVERSATION_METHODS]})
        with patch.object(NativeServices, "describe", without_organization):
            self.assertEqual(set(self.live()), {"sess-one"})
        missing = lambda request, **_kwargs: (_ for _ in ()).throw(
            ModelError(409, "native_adapter_missing", "no kernel"))
        with patch.object(NativeServices, "call", side_effect=missing):
            self.assertEqual(set(self.live()), {"sess-one"})
        self.assertIn("listTaskMetas", advertised)

    def test_a_non_organization_method_still_reports_the_native_error(self):
        """The fallback must not swallow errors the local index cannot answer."""
        from native_services import NativeServices
        from omlx import ModelError
        with patch.object(NativeServices, "call",
                          side_effect=lambda request, **_kwargs: (_ for _ in ()).throw(
                              ModelError(409, "native_adapter_missing", "no kernel"))):
            status, body = self.post("/v1/natsum/gloom", {"service": "tasks", "method": "listTasks",
                                                          "executor": "auto"})
        self.assertEqual(status, 409, body)
        self.assertEqual(body["error"]["code"], "native_adapter_missing")

    # --- degradation -------------------------------------------------------
    def test_an_unreadable_task_index_still_answers_from_history(self):
        """One bad index read must not empty the restored conversation list."""
        self.append("sess-one", "turn-one", text="durable conversation")
        self.assertEqual(set(self.live()), {"sess-one"})
        index = self.root / "owned-native-state" / "features" / ".gloom" / "v2" / "tasks-index.sqlite"
        self.assertTrue(index.is_file(), index)
        index.write_bytes(b"not a sqlite database at all" * 64)
        rows = self.metas()
        self.assertEqual([row["taskId"] for row in rows], ["sess-one"])
        self.assertEqual(rows[0]["title"], "durable conversation")

    # --- drift guard -------------------------------------------------------
    def test_the_three_organization_method_sets_agree(self):
        """local-tasks.mjs, service.py and native_services.py must not drift."""
        from native_services import ORGANIZATION
        source = WORKER.read_text(encoding="utf-8")
        exported = re.search(r"export const organizationMethods=\[([^\]]*)\]", source)
        self.assertIsNotNone(exported, "local-tasks.mjs no longer exports organizationMethods")
        declared = set(re.findall(r'"([^"]+)"', exported.group(1)))
        self.assertEqual(declared, set(LOCAL_CONVERSATION_METHODS))
        self.assertEqual(declared, set(ORGANIZATION))
        self.assertTrue(declared <= set(re.search(r"export const taskMethods=\[([^\]]*)\]",
                                                  source).group(1).replace('"', '"').split('"')))


if __name__ == "__main__":
    unittest.main()
