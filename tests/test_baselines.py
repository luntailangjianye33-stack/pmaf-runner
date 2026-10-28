import copy
import unittest
import hashlib
import json
from pathlib import Path
import tempfile
from pmaf.baselines import baseline, baseline_losses, main, prepare


class Baselines(unittest.TestCase):
    def setUp(self):
        self.q = dict(question_id='q', target_id='t', unit='percent', vintage='first_release',
                      forecast_format='point_conditional_mean', threshold=3, scale=2)
        self.m = {'target': dict(target_id='t', unit='percent', vintage='first_release',
                                reference_period='2026-09', input_multiplier=100,
                                history=[{'period': '2026-08', 'value': 3},
                                         {'period': '2026-07', 'value': 8}])}

    def test_latest_period_not_array_order_and_no_double_conversion(self):
        r = baseline(self.q, self.m)
        self.assertEqual(r['value'], 3)
        r['question_id'] = 'q'
        scores = baseline_losses(self.q, r, 5)
        self.assertEqual(scores['squared_error'], 4)
        self.assertEqual(scores['normalized_squared_error'], 1)

    def test_probability_and_threshold_equality(self):
        self.q['forecast_format'] = 'binary_probability'
        r = baseline(self.q, self.m)
        r['question_id'] = 'q'
        for outcome in (2, 3, 4):
            self.assertEqual(baseline_losses(self.q, r, outcome)['brier_score'], .25)

    def test_invalid_history_and_mismatch(self):
        for history in ([], [{'period': '2026-09', 'value': 2}],
                        [{'period': '2026-08', 'value': None}],
                        [{'period': '2026-08', 'value': 1}] * 2):
            m = copy.deepcopy(self.m)
            m['target']['history'] = history
            with self.assertRaises(ValueError):
                baseline(self.q, m)
        self.m['target']['unit'] = 'euro'
        with self.assertRaises(ValueError):
            baseline(self.q, self.m)

    def test_manifest_validation_and_output_preservation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'dataset'
            root.mkdir()
            self.q['materials'] = 'material.json'
            files = {}
            for name, content in [('questions.json', [self.q]), ('material.json', self.m)]:
                raw = json.dumps(content).encode()
                (root / name).write_bytes(raw)
                files[name] = hashlib.sha256(raw).hexdigest()
            (root / 'manifest.json').write_text(json.dumps({'files': files}))
            result = prepare(root)
            self.assertEqual(result['records'][0]['value'], 3)
            self.assertEqual(result['submission_status'], 'not_submitted')
            out = Path(directory) / 'prepared.json'
            main(['--dataset', str(root), '--out', str(out)])
            saved = out.read_bytes()
            with self.assertRaises(FileExistsError):
                main(['--dataset', str(root), '--out', str(out)])
            self.assertEqual(out.read_bytes(), saved)
            with self.assertRaises(ValueError):
                main(['--dataset', str(root), '--out', str(root / 'new.json')])
            (root / 'material.json').write_text('{}')
            with self.assertRaises(ValueError):
                prepare(root)
