import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

scripts = Path(__file__).resolve().parents[1] / 'scripts'
sys.path.insert(0, str(scripts))
from trial_32 import inspect_dataset
import trial_32


class DatasetGate(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'material.json').write_text('{}')
        questions = [{'question_id': str(i), 'prompt': 'Synthetic preview',
                      'forecast_format': 'binary_probability' if i % 2 else 'point_conditional_mean',
                      'dispatch_enabled': False, 'materials': 'material.json'} for i in range(32)]
        (self.root / 'questions.json').write_text(json.dumps(questions))
        files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.root.iterdir()}
        (self.root / 'manifest.json').write_text(json.dumps({'files': files}))
        self.pin = hashlib.sha256((self.root / 'manifest.json').read_bytes()).hexdigest()

    def test_material_drift_is_rejected(self):
        self.assertEqual(len(inspect_dataset(self.root, self.pin)), 32)
        (self.root / 'material.json').write_text('{"changed":true}')
        with self.assertRaisesRegex(ValueError, 'Dataset file changed'):
            inspect_dataset(self.root, self.pin)

    def test_manifest_replacement_is_rejected(self):
        (self.root / 'manifest.json').write_text('{}')
        with self.assertRaisesRegex(ValueError, 'manifest changed'):
            inspect_dataset(self.root, self.pin)

    def test_restart_preserves_interrupted_run_and_starts_fresh(self):
        root = self.root / 'runs'
        args = ['trial_32', '--dataset', str(self.root), '--manifest-sha256',
                self.pin, '--runs-root', str(root)]
        with patch.object(sys, 'argv', args), patch.object(trial_32.signal, 'signal'), \
                patch.object(trial_32, 'run', side_effect=InterruptedError('stop')):
            with self.assertRaises(InterruptedError):
                trial_32.main()
        old = Path(json.loads((root / 'latest.json').read_text())['run_directory'])
        saved = (old / 'trial.json').read_bytes()
        self.assertEqual(json.loads(saved)['status'], 'FAILED')
        with patch.object(sys, 'argv', args), patch.object(trial_32.signal, 'signal'), \
                patch.object(trial_32, 'run', return_value={
                    'cycles': 1, 'offline_72h_completed': False}):
            trial_32.main()
        new = Path(json.loads((root / 'latest.json').read_text())['run_directory'])
        self.assertNotEqual(old, new)
        self.assertEqual((old / 'trial.json').read_bytes(), saved)
        self.assertFalse(json.loads((new / 'trial.json').read_text())['offline_72h_completed'])
