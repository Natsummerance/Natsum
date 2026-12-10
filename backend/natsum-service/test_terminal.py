"""Fixture-only macOS PTY verification. No access to existing projects or chat data."""
import os
from pathlib import Path
import tempfile
import time
import unittest

from terminal import AVAILABLE, Terminals
from omlx import ModelError


@unittest.skipUnless(AVAILABLE, "Darwin sandbox required")
class TerminalTest(unittest.TestCase):
    def test_read_only_pty(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve() / "qa-root"
            root.mkdir()
            note = root / "note.txt"
            note.write_text("QA-RUN-37\n")
            other = root.parent / "outside"
            other.write_text("OUTSIDE-IS-FORBIDDEN\n")
            os.symlink(other, root / "alias")
            terminal = Terminals(str(root))
            self.addCleanup(terminal.close)
            with self.assertRaises(ModelError):
                terminal.call({"op": "start", "cols": 0, "rows": 26})
            reply = terminal.call({"op": "start", "cols": 90, "rows": 26})
            key = reply["id"]
            text = reply["data"]
            deadline = time.monotonic() + 4
            while "Natsum %" not in text and not reply["exited"] and time.monotonic() < deadline:
                time.sleep(0.05)
                reply = terminal.call({"op": "poll", "id": key})
                text += reply["data"]
            self.assertIn("Natsum %", text, text)
            terminal.call({"op": "resize", "id": key, "cols": 100, "rows": 28})
            reply = terminal.call({"op": "input", "id": key, "data":
                "cat note.txt; cat ../outside; cat alias; echo x > note.txt; wc -c note.txt; exit\r"})
            text = reply["data"]
            while not reply["exited"] and time.monotonic() < deadline:
                time.sleep(0.05)
                reply = terminal.call({"op": "poll", "id": key})
                text += reply["data"]
            self.assertTrue(reply["exited"], text)
            self.assertIn("QA-RUN-37", text)
            self.assertNotIn("OUTSIDE-IS-FORBIDDEN", text)
            self.assertEqual(note.read_text(), "QA-RUN-37\n")
            self.assertFalse(terminal.sessions)


if __name__ == "__main__":
    unittest.main()
