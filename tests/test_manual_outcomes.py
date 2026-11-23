import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from pmaf.accounts import json_bytes
from pmaf.live_operations import cycle


class ManualOutcomesTests(unittest.TestCase):
    def test_manual_mode_keeps_health_backup_and_scoring_freeze(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'manual-outcomes.json').write_bytes(json_bytes({'reason':'operator collects releases'}))
            (root/'scoring-frozen.json').write_bytes(json_bytes({'reason':'frozen'}))
            (root/'questions.json').write_bytes(b'[]')
            (root/'targets.json').write_bytes(b'[]')
            marker=root/'operations/last-backup.json'
            marker.parent.mkdir()
            marker.write_bytes(json_bytes({'at_utc':'2026-11-23T00:00:00Z'}))
            config=dict(state=tmp,dataset=tmp,operations=dict(backup_seconds=9999,backup_max_age_seconds=9999))
            cloud=Mock()
            with patch('pmaf.live_operations.build_plan',return_value={'dataset_manifest_sha256':'a'*64,'assignments':[]}), \
                 patch('pmaf.live_operations.collect') as collect:
                result=cycle(config,cloud,clock=lambda:'2026-11-23T00:00:01Z')
            collect.assert_not_called()
            self.assertEqual(result['issues']['scoring_frozen'],1)
            self.assertEqual(result['forecast_api_calls'],0)
            cloud.publish.assert_called_once()
            self.assertNotIn('scoring_frozen',cloud.publish.call_args.args[1])
