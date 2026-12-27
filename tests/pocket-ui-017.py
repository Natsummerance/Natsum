"""Check Pocket and desktop deep links on a loopback Natsum with temporary history."""
import json
import subprocess
import unittest

import test_permissions_ui_016 as ui


class SessionCatalogOrder(unittest.TestCase):
    sid = 'pocket-catalog-timing'
    setUp = ui.KernelPermissionsUI016.setUp

    def test_restored_model(self):
        restored = self.bridge.models()[0]
        self.bridge.models = lambda: [
            dict(restored, id='other-model', name='Other model'),
            dict(restored, efforts=['low', 'high'], defaultEffort='low'),
        ]
        before = self.server.preferences.call({}, self.server.history)['values'].get('gloom.nativeModelSelection')
        args = json.dumps(dict(origin=self.server.origin, sid=self.sid))
        subprocess.run(['node', 'tests/pocket-ui-017.cjs', args], cwd=ui.fixtures.ROOT, check=True, timeout=120)
        after = self.server.preferences.call({}, self.server.history)['values'].get('gloom.nativeModelSelection')
        self.assertEqual(before, after)
        self.assertFalse(self.model.calls)
        self.assertFalse(self.model.auxiliary_calls)


if __name__ == '__main__':
    unittest.main()
