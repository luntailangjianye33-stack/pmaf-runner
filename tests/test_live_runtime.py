import tempfile
import unittest
from pathlib import Path
from pmaf.accounts import digest,json_bytes
from pmaf.live_runtime import opening_decision,verify_narrated_acceptance


class OpeningReviewTests(unittest.TestCase):
    def test_narrated_activation_requires_matching_success_for_every_model(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/'acceptance.json'
            plan={'assignments':[dict(model_config_id=m,model=dict(provider='test',api_model_id=m)) for m in ('a','b')]}
            rows=[dict(model_config_id=m,provider='test',api_model_id=m,passed=True,
                       probe='narrated-iana-chain-v4',document_image='sha256:'+'a'*64) for m in ('a','b')]
            def check(report):
                raw=json_bytes(report);path.write_bytes(raw)
                verify_narrated_acceptance(plan,{'narrated_acceptance_sha256':digest(raw)},path)
            check(rows)
            for invalid in (rows[:1], [rows[0],rows[0]], [rows[0],dict(rows[1],passed=False)],
                            [rows[0],dict(rows[1],api_model_id='old')]):
                with self.assertRaises(ValueError): check(invalid)
            with self.assertRaisesRegex(ValueError,'differs'):
                verify_narrated_acceptance(plan,{'narrated_acceptance_sha256':'incorrect'},path)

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
