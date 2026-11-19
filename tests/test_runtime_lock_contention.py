import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pmaf.live_runtime import Runtime
from pmaf.scheduler import RunnerLock, RunnerLockBusy


class RuntimeLockContentionTests(unittest.TestCase):
    def test_backup_contention_preserves_running_assignments_then_recovers(self):
        with tempfile.TemporaryDirectory() as tmp:
            runtime = object.__new__(Runtime)
            runtime.root = Path(tmp)
            runtime.plan = {'experiment_id': 'test'}
            future = object()
            runtime.pending = {'assignment': future}
            with patch.object(runtime, '_tick', side_effect=[RunnerLockBusy('busy'), {'status': 'ok'}]):
                self.assertEqual(runtime.tick()['status'], 'waiting_for_shared_lock')
                self.assertIs(runtime.pending['assignment'], future)
                self.assertEqual(runtime.tick()['status'], 'ok')

    def test_other_runtime_errors_are_not_suppressed(self):
        runtime = object.__new__(Runtime)
        with patch.object(runtime, '_tick', side_effect=RuntimeError('broken')):
            with self.assertRaisesRegex(RuntimeError, 'broken'):
                runtime.tick()

    def test_lock_contention_has_specific_type_and_releases(self):
        with tempfile.TemporaryDirectory() as tmp:
            with RunnerLock(tmp):
                with self.assertRaises(RunnerLockBusy):
                    with RunnerLock(tmp):
                        self.fail('Second owner acquired lock')
            with RunnerLock(tmp):
                pass
