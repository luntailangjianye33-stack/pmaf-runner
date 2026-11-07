import json
import unittest
from unittest.mock import patch
import test_runtime_plan as plan_fixture
from pmaf.accounts import digest,json_bytes
from pmaf.configuration import read_json
from pmaf.runtime_plan import build_plan
from pmaf.live_dispatch import dispatch_tick
from pmaf.baseline_submission import submit_due
from pmaf.live_outcomes import export_scores
from pmaf.store import immutable


class Lifecycle(unittest.TestCase):
    def test_submission_restart_resolution_scores_and_missing_denominators(self):
        fixture=plan_fixture.RuntimePlan();fixture.setUp();self.addCleanup(fixture.doCleanups)
        f=fixture.fixture;f.files['targets.json']=[dict(target_id='t1',reference_period='2026-10')]
        fixture.save();plan=build_plan(f.root);state=f.out
        def execute(a):
            return dict(value=4,started_at_utc='2026-11-02T10:00:01Z',received_at_utc='2026-11-02T10:01:00Z')
        stamp='2026-11-02T10:00:01Z'
        self.assertEqual(dispatch_tick(plan,state/'dispatch',execute,clock=lambda:stamp)['received'],3)
        self.assertEqual(dispatch_tick(plan,state/'dispatch',execute,clock=lambda:stamp)['existing'],3)
        with patch('pmaf.baseline_submission.now',return_value=stamp):
            self.assertEqual(submit_due(f.root,state/'baselines',plan['dataset_manifest_sha256'])['submitted'],3)
        export_scores(f.root,state,plan,clock=lambda:'2026-11-03T10:00:00Z')
        self.assertEqual(len(read_json(state/'analysis/rows.json')),6)
        self.assertIsNone(read_json(state/'analysis/summary.json')['groups'][0]['forecasters']['m']['mean_loss'])
        folder=state/'outcomes/t1';raw=b'official fixture value 2'
        immutable(folder/'source.txt',raw)
        outcome=dict(status='resolved',dataset_manifest_sha256=plan['dataset_manifest_sha256'],
            target_id='t1',unit='percent',vintage='first_release',reference_period='2026-10',
            value=2,initial_publication_utc='2026-11-09T10:00:00Z',resolved_at_utc='2026-11-09T10:02:00Z',
            reviewer='fixture',locator='table 1 row 2 column 3',sources=[dict(url='https://ec.europa.eu/fixture',
                acquired_at_utc='2026-11-09T10:01:00Z',path='source.txt',sha256=digest(raw))])
        immutable(folder/'outcome.json',json_bytes(outcome))
        export_scores(f.root,state,plan,clock=lambda:'2026-11-09T10:03:00Z')
        report=read_json(state/'analysis/summary.json')
        self.assertEqual(report['groups'][0]['forecasters']['m']['mean_loss'],1)
        self.assertEqual(report['groups'][0]['forecasters']['naive_last_observation_v1']['mean_loss'],.25)
        export_scores(f.root,state,plan,clock=lambda:'2026-11-11T00:00:00Z')
        self.assertEqual(read_json(state/'analysis/summary.json')['groups'][0]['forecasters']['m']['mean_loss'],1)
        (folder/'source.txt').write_bytes(b'changed')
        self.assertIn('t1',export_scores(f.root,state,plan,clock=lambda:'2026-11-11T00:00:00Z'))
