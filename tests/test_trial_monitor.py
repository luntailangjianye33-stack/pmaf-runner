import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from datetime import datetime, timezone, timedelta

spec = importlib.util.spec_from_file_location('trial_monitor', Path(__file__).parents[1] / 'scripts/trial_monitor.py')
monitor = importlib.util.module_from_spec(spec)
spec.loader.exec_module(monitor)


class MonitorTests(unittest.TestCase):
    def test_health_failure_staleness_and_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            run = root / 'run-test'
            (run / 'endurance').mkdir(parents=True)
            (root / 'latest.json').write_text(json.dumps({'run_directory': str(run)}))
            at = datetime.now(timezone.utc)
            (run / 'trial.json').write_text(json.dumps({'status': 'RUNNING'}))
            (run / 'endurance/soak.json').write_text(json.dumps({'status': 'RUNNING', 'started_at_utc': at.isoformat()}))
            self.assertEqual(monitor.inspect(root, 'active', at)[0], {})
            self.assertIn('service_not_active', monitor.inspect(root, 'failed', at)[0])
            self.assertIn('progress_stale', monitor.inspect(root, 'active', at + timedelta(seconds=2101))[0])
            (run / 'trial.json').write_text(json.dumps({'status': 'FAILED'}))
            self.assertIn('trial_failed', monitor.inspect(root, 'active', at)[0])
            (run / 'trial.json').write_text(json.dumps({'status': 'PASS', 'offline_72h_completed': True}))
            self.assertEqual(monitor.inspect(root, 'inactive', at + timedelta(days=4))[0], {})

    def test_rejects_outside_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'latest.json').write_text(json.dumps({'run_directory': str(root.parent)}))
            with self.assertRaises(ValueError):
                monitor.inspect(root, 'active', datetime.now(timezone.utc))
