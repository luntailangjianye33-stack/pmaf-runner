import importlib.util
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


def script(name):
    path = Path(__file__).resolve().parents[1] / 'scripts' / (name + '.py')
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class EnduranceEvidence(unittest.TestCase):
    def test_short_trial_never_certifies_72_hours(self):
        module = script('soak_step8')
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'probe'
            def cycle(args, **kwargs):
                target = Path(args[-1])
                target.mkdir()
                (target/'result.json').write_text('{"status":"PASS"}')
                return SimpleNamespace(returncode=0)
            with patch.object(module.subprocess, 'run', side_effect=cycle), \
                 patch.object(module.time, 'monotonic', side_effect=[0, 5]), \
                 patch.object(module.time, 'time', side_effect=[100, 105]):
                result = module.run(out, hours=0.001)
            self.assertEqual(result['status'], 'PASS')
            self.assertFalse(result['offline_72h_completed'])
            self.assertFalse(result['production_72h_verified'])
            with self.assertRaises(FileExistsError):
                module.run(out)

    def test_failed_cycle_is_recorded(self):
        module = script('soak_step8')
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp) / 'probe'
            with patch.object(module.subprocess, 'run', return_value=SimpleNamespace(returncode=1)):
                with self.assertRaises(RuntimeError):
                    module.run(out, hours=0.001)
            record = json.loads((out/'soak.json').read_text())
            self.assertEqual(record['status'], 'FAILED')
            self.assertFalse(record['production_72h_verified'])

    def test_calendar_refuses_modified_archive(self):
        module = script('recheck_calendar')
        with tempfile.TemporaryDirectory() as temp:
            events = Path(temp)/'events.json'
            events.write_text('[]')
            events.with_suffix('.json.provenance.json').write_text(
                '{"status":200,"sha256":"incorrect"}')
            with self.assertRaisesRegex(ValueError, 'digest mismatch'):
                module.check(temp, events)
