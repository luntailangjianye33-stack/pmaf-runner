import tempfile
import unittest
from pathlib import Path
from pmaf.accounts import digest,json_bytes
from pmaf.live_readiness import inspect_progress,inspect_manual_outcomes,require_acceptance,source_hashes


class ReadinessTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.a=dict(run_id='a'*64,time=dict(presentation_utc='2026-11-25T10:00:00Z',
            submission_deadline_utc='2026-11-25T12:00:00Z'))
        self.plan={'assignments':[self.a]}
        self.folder=self.root/'dispatch/assignments'/self.a['run_id']
        self.folder.mkdir(parents=True)
    def test_unstarted_assignment_alerts_after_dispatch_tolerance(self):
        self.assertEqual(inspect_progress(self.root,self.plan,'2026-11-25T09:00:00Z')['issues'],{})
        r=inspect_progress(self.root,self.plan,'2026-11-25T10:01:01Z')
        self.assertEqual(r['issues']['dispatch_not_started'],1)
    def test_held_is_visible_before_deadline(self):
        (self.folder/'dispatch_receipt.json').write_bytes(json_bytes({'status':'held'}))
        self.assertEqual(inspect_progress(self.root,self.plan,'2026-11-25T10:00:30Z')['issues']['assignment_held'],1)
    def test_received_requires_matching_json_and_nonempty_markdown(self):
        raw=json_bytes({'value':0.5})
        (self.folder/'submission.json').write_bytes(raw)
        (self.folder/'dispatch_receipt.json').write_bytes(json_bytes({'status':'received','submission_sha256':digest(raw)}))
        self.assertEqual(inspect_progress(self.root,self.plan,'2026-11-25T10:01:00Z')['issues']['answer_artifacts_missing'],1)
        notes=self.folder/'run/notes';notes.mkdir(parents=True)
        (notes/'reason.md').write_text('Synthetic evidence.')
        self.assertEqual(inspect_progress(self.root,self.plan,'2026-11-25T10:01:00Z')['issues'],{})
        (self.folder/'submission.json').write_bytes(b'{}')
        self.assertEqual(inspect_progress(self.root,self.plan,'2026-11-25T10:01:00Z')['issues']['answer_artifacts_missing'],1)
    def test_deadline_without_submission_is_counted(self):
        r=inspect_progress(self.root,self.plan,'2026-11-25T12:00:01Z')
        self.assertEqual(r['issues']['submission_shortfall'],1)
    def test_missing_manual_result_alerts_before_processing_deadline(self):
        (self.root/'manual-outcomes.json').write_bytes(b'{}')
        (self.root/'questions.json').write_bytes(b'[]')
        (self.root/'targets.json').write_bytes(json_bytes([dict(target_id='t',time=dict(
            release_utc='2026-12-02T10:00:00Z',scoring_deadline_utc='2026-12-03T10:00:00Z'))]))
        self.assertEqual(inspect_manual_outcomes(self.root,self.root,self.plan,'2026-12-02T10:59:59Z'),{})
        self.assertEqual(inspect_manual_outcomes(self.root,self.root,self.plan,'2026-12-02T11:00:00Z'),{'manual_outcome_pending':1})
        self.assertEqual(inspect_manual_outcomes(self.root,self.root,self.plan,'2026-12-03T10:00:01Z'),{'manual_outcome_overdue':1})
    def test_acceptance_binds_dataset_code_and_vm_verification(self):
        plan={'dataset_manifest_sha256':'a'*64}
        with self.assertRaises(FileNotFoundError):require_acceptance(self.root,plan)
        report=dict(status='PASS',vm_verified=True,source_manifest_sha256='a'*64,runner_source_sha256=source_hashes())
        path=self.root/'safety-acceptance.json';path.write_bytes(json_bytes(report))
        require_acceptance(self.root,plan)
        for field,value in [('vm_verified',False),('source_manifest_sha256','b'*64),('runner_source_sha256',{})]:
            changed=dict(report,**{field:value});path.write_bytes(json_bytes(changed))
            with self.assertRaises(ValueError):require_acceptance(self.root,plan)
