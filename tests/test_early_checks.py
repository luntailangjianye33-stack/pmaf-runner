import tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from pmaf.accounts import json_bytes
from pmaf.live_preflight import collect_early


class EarlyChecks(unittest.TestCase):
    def test_two_early_stages_do_not_replace_formal_decision(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);dataset=root/'dataset';dataset.mkdir()
            (dataset/'targets.json').write_bytes(json_bytes([dict(target_id='t',time={'presentation_utc':'2026-11-25T10:00:00Z'})]))
            (dataset/'questions.json').write_bytes(json_bytes([dict(target_id='t',question_id='q')]))
            with patch('pmaf.live_preflight.check_target',return_value=None) as check:
                collect_early(dataset,root/'state','a'*64,clock=lambda:'2026-11-24T10:00:00Z')
                self.assertEqual(check.call_args.args[1],root/'state/early-checks/24h')
                collect_early(dataset,root/'state','a'*64,clock=lambda:'2026-11-25T09:00:00Z')
                self.assertEqual(check.call_args.args[1],root/'state/early-checks/1h')
                collect_early(dataset,root/'state','a'*64,clock=lambda:'2026-11-25T09:55:00Z')
                self.assertEqual(check.call_count,2)
