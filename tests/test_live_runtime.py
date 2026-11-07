import tempfile
import unittest
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from pmaf.accounts import digest,json_bytes
from pmaf.live_runtime import Runtime, opening_decision, verify_narrated_acceptance
from pmaf.runtime_plan import NOVEMBER_6_EXPERIMENT


class OpeningReviewTests(unittest.TestCase):
    def test_first_session_retry_preserves_originals_and_cannot_resend(self):
        with tempfile.TemporaryDirectory() as temp:
            runtime = object.__new__(Runtime)
            runtime.root = Path(temp)
            opening, stamp, deadline = ('2026-11-06T10:00:00Z', '2026-11-06T11:00:00Z',
                                        '2026-11-06T12:00:00Z')
            assignments, originals = [], {}
            for model, status in [('anthropic-sonnet','held'), ('deepseek-flash','held'),
                                  ('another-model','held'), ('anthropic-sonnet','received')]:
                for _ in range(4):
                    run_id = f'run-{len(assignments)}'
                    assignments.append(dict(model_config_id=model, run_id=run_id,
                        time=dict(presentation_utc=opening, submission_deadline_utc=deadline)))
                    receipt = runtime.root/'dispatch/assignments'/run_id/'dispatch_receipt.json'
                    receipt.parent.mkdir(parents=True)
                    originals[receipt] = json_bytes({'status':status})
                    receipt.write_bytes(originals[receipt])
            runtime.plan = dict(experiment_id=NOVEMBER_6_EXPERIMENT, first_opening_utc=opening,
                                assignments=assignments)
            runtime.executor = ThreadPoolExecutor(max_workers=2)
            with patch('pmaf.live_runtime.now', return_value=stamp), patch.object(
                    runtime, 'execute', return_value={'received_at_utc':stamp}) as execute:
                runtime.retry_held()
                with self.assertRaisesRegex(ValueError, 'already been claimed'):
                    runtime.retry_held()
                self.assertEqual({call.args[0]['run_id'] for call in execute.call_args_list},
                                 {a['run_id'] for a in assignments[:8]})
                self.assertEqual(execute.call_count, 8)
            self.assertEqual({p:p.read_bytes() for p in originals}, originals)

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
