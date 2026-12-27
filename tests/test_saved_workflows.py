"""Persistence and cancellation of locally scheduled Gloom workflows."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import threading
import unittest

from saved_workflows import ModelError, SavedRun, cancel_workflow, directory, journal, owns_session


class WorkflowLifecycle(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.cancelled = []
        self.runs = SimpleNamespace(
            lease=SimpleNamespace(name=str(Path(root.name) / "lease")),
            server=None, workspace=root.name, lock=threading.Condition(),
            workflows={}, rows={}, cancel=self.cancelled.append,
        )
        self.run = SavedRun(self.runs, None, False, {"name":"check","executor":"zcode"}, {"meta":{}})
        self.runs.workflows[self.run.key] = self.run
        self.run.save()

    def test_empty_artifact_is_preserved_without_a_client_terminal_override(self):
        from history import History
        w = self.run
        history = History(str(Path(self.runs.workspace) / "history.sqlite"),
                          str(Path(self.runs.workspace) / "project"), None)
        self.addCleanup(history.close)
        w.server = SimpleNamespace(history=history)
        w.selection = dict(id="workflow-test")
        w.finish({"status": "completed", "artifact": ""})
        turn, = history.call(dict(op="load", sessionId=w.sid))["turns"]
        self.assertEqual(turn["answer"], '""')
        self.assertEqual(turn["workflowStep"]["runId"], w.key)
        with self.assertRaises(ModelError) as caught:
            history.call(dict(op="append", sessionId=w.sid, expectedTurnCount=1,
                              nativeCompleted=True, turn={**turn, "id": "forged", "answer": ""}))
        self.assertEqual(caught.exception.code, "invalid_request")

    def test_only_matching_session_can_stop_active_actor_once(self):
        w = self.run
        w.current = "first"
        self.runs.rows[w.current] = {"done":False}
        with self.assertRaises(ModelError):
            cancel_workflow(self.runs, "b"*32, w.key)
        self.assertFalse(w.cancel_requested.is_set())
        self.assertTrue(cancel_workflow(self.runs, w.sid, w.key))
        self.assertFalse(cancel_workflow(self.runs, w.sid, w.key))
        self.assertEqual(self.cancelled, ["first"])

    def test_restored_session_keeps_ownership_after_service_restart(self):
        w = self.run
        self.runs.workflows.clear()
        self.assertTrue(owns_session(self.runs, w.sid))
        self.assertTrue(owns_session(self.runs, w.sid, w.key))
        self.assertFalse(owns_session(self.runs, "b"*32, w.key))
        self.assertEqual(journal(self.runs, w.key, w.sid)["stopReason"], "interrupted")
        self.assertFalse(cancel_workflow(self.runs, w.sid, w.key))
        self.assertFalse(self.cancelled)

    def test_invalid_or_unrelated_history_is_ignored(self):
        w = self.run
        self.runs.workflows.clear()
        for bad in ("{}", "null", "{", '{"runId":"different"}'):
            (directory(self.runs) / (w.key+".json")).write_text(bad)
            self.assertFalse(owns_session(self.runs, w.sid))
            self.assertFalse(owns_session(self.runs, w.sid, w.key))

    def test_cancel_during_transition_stops_without_targeting_next_turn(self):
        w = self.run
        self.assertTrue(cancel_workflow(self.runs, w.sid, w.key))
        self.assertTrue(w.cancel_requested.is_set())
        self.assertEqual(self.cancelled, [])

    def test_settled_run_is_unchanged(self):
        w = self.run
        w.row["status"] = "completed"
        w.save()
        self.assertFalse(cancel_workflow(self.runs, w.sid, w.key))
        self.runs.workflows.clear()
        self.assertFalse(cancel_workflow(self.runs, w.sid, w.key))
        self.assertEqual(journal(self.runs, w.key, w.sid)["status"], "completed")
