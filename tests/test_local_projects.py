"""Project registration through the real Gloom service and SQLite, without models."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend/natsum-service"))
from history import History
from local_features import LocalFeatures
from omlx import ModelError


class LocalProjects(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="natsum-projects-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.launch = self.root / "launch"
        self.other = self.root / "other"
        self.launch.mkdir()
        self.other.mkdir()
        self.profile = self.root / "state"
        self.worker = LocalFeatures(str(self.launch), self.profile)
        self.addCleanup(lambda: self.worker.close())

    def call(self, method, *args):
        return self.worker.call({"service": "project", "method": method, "args": list(args)})

    def test_add_edit_remove_restore_preserves_files_tasks_and_history(self):
        sentinel = self.other / "source.txt"
        sentinel.write_text("synthetic source remains", encoding="utf-8")
        project = self.call("saveProject", {"roots": [str(self.other)], "reuseExistingRoot": True})
        self.assertEqual(self.call("saveProject", {"roots": [str(self.other)], "reuseExistingRoot": True})["id"], project["id"])
        updated = self.call("saveProject", {"id": project["id"], "name": "Renamed project", "pinned": True})
        self.assertEqual(updated["name"], "Renamed project")
        self.assertTrue(updated["pinned"])
        self.assertEqual(self.call("prepareSession", {"projectId": project["id"]}), {
            "workspacePath": str(self.other), "additionalDirectories": [], "projectId": project["id"],
        })
        # Create only our synthetic CLI index row through the original repository.
        script = """
import {TaskIndexRepo,setDataBaseDir} from './backend/natsum-core/src/upstream-services.mjs';
setDataBaseDir(process.argv[1]);
await new TaskIndexRepo(undefined,'local').applyCliFacts({meta:{taskId:'synthetic-session',traceId:'synthetic-session',title:'Synthetic history',workspacePath:process.argv[2],createdAt:100,updatedAt:200,mode:'default',provider:'gloom'}});
"""
        subprocess.run(["node", "--input-type=module", "-e", script, str(self.profile / "features"), str(self.other)], cwd=ROOT, check=True, capture_output=True, text=True)
        history = History(str(self.root / "history.sqlite"), str(self.other), None)
        self.addCleanup(history.close)
        turn = {"id": "synthetic-turn", "text": "Synthetic request", "answer": "Synthetic answer", "reasoning": "", "model": "fixture", "started": 100, "ended": 200, "state": "completedSuccess"}
        history.call({"op": "append", "sessionId": "synthetic-session", "expectedTurnCount": 0, "turn": turn})
        before = self.call("readTree", {"includeDeleted": True})
        task = next(row for row in before["tasks"] if row["taskId"] == "synthetic-session")
        self.assertEqual(task["projectId"], project["id"])
        self.call("deleteProject", project["id"])
        self.call("deleteProject", project["id"])
        self.assertNotIn(project["id"], [row["id"] for row in self.call("readProjects")])
        deleted = self.call("readTree", {"includeDeleted": True})
        self.assertTrue(next(row for row in deleted["projects"] if row["id"] == project["id"])["deleted"])
        self.assertEqual(next(row for row in deleted["tasks"] if row["taskId"] == "synthetic-session"), task)
        self.assertEqual(sentinel.read_text(encoding="utf-8"), "synthetic source remains")
        self.assertEqual(history.call({"op": "load", "sessionId": "synthetic-session"})["turns"], [turn])
        restored = self.call("restoreProject", project["id"])
        self.assertFalse(restored["deleted"])
        self.assertEqual(restored["roots"], updated["roots"])

    def test_picker_validation_and_file_scope(self):
        (self.other / "nested").mkdir()
        directory = self.call("readDirectory", {"path": str(self.other)})
        self.assertEqual(directory["path"], str(self.other))
        self.assertEqual([entry["name"] for entry in directory["entries"]], ["nested"])
        for params in ({"roots": [str(self.root / "missing")]}, {"roots": ["relative"]}, {"roots": [str(self.other)], "hostId": "another-host"}):
            with self.subTest(params=params), self.assertRaises(ModelError):
                self.call("saveProject", params)
        with self.assertRaises(ModelError):
            self.worker.call({"service": "file", "method": "readdir", "args": [{"path": str(self.other)}]})
        with self.assertRaises(ModelError):
            self.call("deleteProjectData", "anything")

    def test_registration_survives_restart_and_removed_launch_stays_removed(self):
        launch = next(row for row in self.call("readProjects") if row["roots"][0]["rootPath"] == str(self.launch))
        other = self.call("saveProject", {"roots": [str(self.other)]})
        self.call("deleteProject", launch["id"])
        self.worker.close()
        self.worker = LocalFeatures(str(self.launch), self.profile)
        self.assertEqual([row["id"] for row in self.call("readProjects")], [other["id"]])


if __name__ == "__main__":
    unittest.main()
