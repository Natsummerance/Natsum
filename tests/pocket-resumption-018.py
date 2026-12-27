"""Exercise the real mobile renderer on disposable local workspaces; no account or model."""
import json
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / 'tests'), str(ROOT / 'backend/natsum-service')]
import test_permissions_ui_016 as ui


class PocketRecovery(unittest.TestCase):
    sid = 'pocket-owned-session'
    setUp = ui.KernelPermissionsUI016.setUp

    def test_member_devices_admin_and_recovery(self):
        payload = json.dumps({'origin': self.server.origin, 'sid': self.sid})
        subprocess.run(['node', 'tests/pocket-resumption-018.cjs', payload],
                       cwd=ui.fixtures.ROOT, timeout=175, check=True)
        self.assertFalse(self.model.calls)
        self.assertFalse(self.model.auxiliary_calls)


if __name__ == '__main__':
    unittest.main()
