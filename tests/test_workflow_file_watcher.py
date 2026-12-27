"""Exercise the original watcher through the desktop service, including lazy folders."""
from pathlib import Path
import time
import unittest

import test_native_services as fixture


class SavedWorkflowWatcherTests(unittest.TestCase):
    setUp = fixture.NativeServicesTests.setUp
    call = fixture.NativeServicesTests.call

    def watch_changes(self, scope, requested, actual):
        watch = self.call('fileWatcher', 'watch', {'path': str(requested)})
        self.addCleanup(self.call, 'fileWatcher', 'unwatch', watch)
        self.call('events', 'subscribe', {'id': scope, 'service': 'fileWatcher',
                                         'event': 'onDynamicChange', 'arg': watch['id']})
        self.addCleanup(self.call, 'events', 'unsubscribe', {'id': scope})
        cursor = 0
        file = actual/'sample.dwf.ts'
        for attempt in range(2):
            actual.mkdir(parents=True, exist_ok=True)
            file.write_text(f'phase("test-{attempt}")', encoding='utf-8')
            end = time.monotonic() + 4
            while time.monotonic() < end:
                batch = self.call('events', 'poll', {'id': scope, 'after': cursor})
                cursor = batch['cursor']
                if batch['events']:
                    for event in batch['events']:
                        self.assertEqual(event['value']['dirPath'], str(requested))
                        changed = event['value'].get('changedPath')
                        if changed:
                            self.assertEqual(changed, str(requested/file.name))
                    break
                time.sleep(.04)
            else:
                self.fail('Missed a workflow save')
        self.call('fileWatcher', 'unwatch', watch)
        file.write_text('phase("after release")', encoding='utf-8')
        time.sleep(.2)
        self.assertFalse(self.call('events', 'poll', {'id': scope, 'after': cursor})['events'])

    def test_project_and_global_can_watch_before_the_first_save(self):
        for scope in ('project', 'global'):
            info = self.call('agent', 'listSavedWorkflows', {'scope': scope, 'workspacePath': str(self.work)})
            target = Path(info['dir'])
            self.assertFalse(target.exists())
            self.watch_changes(scope, target, target)
            if scope == 'global':
                self.call('fileWatcher', 'watch', {'path': str(target.parent)}, status=400)

    def test_legacy_alias_and_symlink_boundary(self):
        self.watch_changes('legacy', self.work/'.gloom/workflows', self.work/'.zcode/workflows')
        outside = self.work/'outside'
        outside.symlink_to(self.work.parent, target_is_directory=True)
        self.call('fileWatcher', 'watch', {'path': str(outside)}, status=400)
