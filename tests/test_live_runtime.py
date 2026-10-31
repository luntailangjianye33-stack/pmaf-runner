import tempfile
import unittest
from pathlib import Path
from pmaf.accounts import digest,json_bytes
from pmaf.live_runtime import opening_decision


class OpeningReviewTests(unittest.TestCase):
    def test_fresh_evidence_is_required_and_bound_to_dataset(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp); folder=root/'preflight/q';folder.mkdir(parents=True)
            evidence=b'official calendar';(folder/'source').write_bytes(evidence)
            assignment=dict(question_id='q',dataset_manifest_sha256='a'*64,
                time={'presentation_utc':'2026-11-02T10:00:00Z'})
            record=dict(question_id='q',dataset_manifest_sha256='a'*64,status='PASS',
                checked_at_utc='2026-11-02T09:57:00Z',reviewer='rule-v1',reason='unchanged',
                evidence={'source':digest(evidence)})
            (folder/'decision.json').write_bytes(json_bytes(record))
            opening_decision(root,assignment,'2026-11-02T10:00:00Z')
            (folder/'source').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed'):
                opening_decision(root,assignment,'2026-11-02T10:00:00Z')
            (folder/'source').write_bytes(evidence)
            record['checked_at_utc']='2026-11-02T09:54:59Z'
            (folder/'decision.json').write_bytes(json_bytes(record))
            with self.assertRaisesRegex(ValueError,'stale'):
                opening_decision(root,assignment,'2026-11-02T10:00:00Z')
