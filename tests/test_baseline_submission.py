import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from pmaf.accounts import digest, json_bytes
from pmaf.baseline_submission import submit_due


class BaselineSubmission(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name) / 'dataset'
        self.out = Path(self.tmp.name) / 'run'
        self.root.mkdir()
        t = dict(presentation_utc='2026-11-02T10:00:00Z',
                 submission_deadline_utc='2026-11-02T12:00:00Z',
                 release_utc='2026-11-09T10:00:00Z', scoring_deadline_utc='2026-11-10T10:00:00Z')
        self.files = {
            'questions.json': [dict(question_id='q1',target_id='t1',unit='percent',
                vintage='first_release',forecast_format='point_conditional_mean',
                materials='m.json',time=t,eligibility_status='PASS',threshold=None,scale=2)],
            'm.json': {'target': dict(target_id='t1',unit='percent',vintage='first_release',
                 reference_period='2026-10', history=[{'period':'2026-09','value':3}])},
            'experiment.json': dict(experiment_id='test',formal_freeze=True,repetitions_planned=3,
                start_utc='2026-11-01T00:00:00Z',end_utc='2026-12-08T00:00:00Z',
                lead_hours=168,response_hours=2,scoring_allowance_hours=24),
            'readiness.json': dict(eligible=1,held=0)}
        self.pin = self.save()

    def save(self):
        hashes = {}
        for name, obj in self.files.items():
            raw=json_bytes(obj); (self.root/name).write_bytes(raw); hashes[name]=digest(raw)
        raw=json_bytes(dict(formal_freeze=True,frozen_at_utc='2026-10-29T00:00:00Z',files=hashes))
        (self.root/'manifest.json').write_bytes(raw)
        return digest(raw)

    def tick(self, time):
        with patch('pmaf.baseline_submission.now', return_value=time):
            return submit_due(self.root, self.out, self.pin)

    def test_eu27_requires_registration_before_baseline_submission(self):
        from pmaf.runtime_plan import EU27_EXPERIMENT
        self.files['experiment.json']['experiment_id']=EU27_EXPERIMENT
        self.pin=self.save()
        with self.assertRaisesRegex(ValueError,'verified activation'):
            self.tick('2026-11-02T10:00:01Z')

    def test_eu27_valid_registration_allows_baseline(self):
        from pmaf.runtime_plan import EU27_EXPERIMENT
        self.files['experiment.json'].update(experiment_id=EU27_EXPERIMENT,content_frozen=True)
        self.save()
        manifest=json.loads((self.root/'manifest.json').read_text())
        manifest.update(content_frozen=True,content_frozen_at_utc='2026-10-29T00:00:00Z')
        raw=json_bytes(manifest); (self.root/'manifest.json').write_bytes(raw); pin=digest(raw)
        activation={'dataset_manifest_sha256':pin,'acceptance_passed':True,
            'frozen_at_utc':'2026-10-30T01:00:00Z','osf_registration':{'id':'test0',
            'dataset_manifest_sha256':pin,'submitted_at_utc':'2026-10-30T00:00:00Z'}}
        with patch('pmaf.baseline_submission.now',return_value='2026-11-02T10:00:01Z'):
            result=submit_due(self.root,self.out,pin,activation=activation,preflight=lambda *a:None)
        self.assertEqual(result['submitted'],3)

    def test_real_submission_contract_and_restart_no_duplicates(self):
        self.assertEqual(self.tick('2026-11-02T09:00:00Z')['waiting'],3)
        self.assertEqual(self.tick('2026-11-02T10:00:01Z')['submitted'],3)
        self.assertEqual(self.tick('2026-11-02T10:01:00Z')['existing'],3)
        receipts=list(self.out.glob('baseline_submissions/*/receipt.json'))
        self.assertEqual(len(receipts),3)
        for path in receipts:
            record=json.loads(path.read_text())
            self.assertEqual(record['decision']['value'],3)
            self.assertEqual(record['decision']['status'],'accepted')
            self.assertEqual(record['received_at_utc'],'2026-11-02T10:00:01Z')

    def test_hold_never_becomes_submission(self):
        self.files['questions.json'][0]['eligibility_status']='HOLD'; self.pin=self.save()
        with self.assertRaises(ValueError): self.tick('2026-11-02T10:00:01Z')
        self.assertFalse(self.out.exists())

    def test_failed_preflight_holds_without_fabricated_submission(self):
        def pending(*args): raise ValueError('pending')
        with patch('pmaf.baseline_submission.now',return_value='2026-11-02T10:00:01Z'):
            result=submit_due(self.root,self.out,self.pin,preflight=pending)
        self.assertEqual(result['held'],3)
        self.assertFalse(list(self.out.glob('baseline_submissions/*/answer.json')))

    def test_late_opening_is_not_a_valid_baseline(self):
        self.assertEqual(self.tick('2026-11-02T10:01:01Z')['missed'],3)

    def test_missed_window_is_missing_and_not_backdated(self):
        self.assertEqual(self.tick('2026-11-02T12:00:01Z')['missed'],3)
        for path in self.out.glob('baseline_submissions/*/receipt.json'):
            self.assertEqual(json.loads(path.read_text())['status'],'unsubmitted')
        self.assertEqual(self.tick('2026-11-02T12:00:02Z')['existing'],3)

    def test_modified_answer_and_interrupted_write_are_detected(self):
        self.tick('2026-11-02T10:00:01Z')
        folder=next(self.out.glob('baseline_submissions/*'))
        (folder/'answer.json').write_text('{"prediction":9}')
        with self.assertRaises(ValueError): self.tick('2026-11-02T10:01:00Z')
