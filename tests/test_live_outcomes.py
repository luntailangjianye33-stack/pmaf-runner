import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from pmaf.accounts import digest, json_bytes
from pmaf.configuration import read_json
from pmaf.live_outcomes import export_scores, score_submission


class LiveScoring(unittest.TestCase):
    def test_frozen_scoring_does_not_read_inputs_or_modify_existing_exports(self):
        with TemporaryDirectory() as temp:
            root=Path(temp); (root/'scoring-frozen.json').write_text('{}')
            analysis=root/'analysis'; analysis.mkdir()
            report=analysis/'rows.csv'; report.write_bytes(b'preserved')
            self.assertEqual(export_scores(root/'missing-dataset',root,{}),{'scoring_frozen':1})
            self.assertEqual(report.read_bytes(),b'preserved')
            self.assertEqual(sorted(p.name for p in root.iterdir()),['analysis','scoring-frozen.json'])

    def test_csv_exports_mixed_unresolved_and_scored_rows(self):
        import csv
        from unittest.mock import patch
        with TemporaryDirectory() as temp:
            root=Path(temp); dataset=root/'dataset'; dataset.mkdir()
            questions=[dict(self.q,question_id='q1',target_id='t1'),
                       dict(self.q,question_id='q2',target_id='t2')]
            (dataset/'questions.json').write_bytes(json_bytes(questions))
            (dataset/'experiment.json').write_bytes(json_bytes(dict(repetitions_planned=1,
                end_utc='2026-12-08T00:00:00Z')))
            assignments=[dict(question_id=q['question_id'],model_config_id='model',repetition=1,
                run_id=q['question_id']) for q in questions]
            plan=dict(dataset_manifest_sha256='manifest',assignments=assignments,
                baseline_records=[dict(question_id=q['question_id'],method='baseline') for q in questions])
            folder=root/'dispatch/assignments/q2'; folder.mkdir(parents=True)
            raw=json_bytes(self.s); (folder/'submission.json').write_bytes(raw)
            (folder/'dispatch_receipt.json').write_bytes(json_bytes(dict(status='received',submission_sha256=digest(raw))))
            outcome=root/'outcomes/t2/outcome.json'; outcome.parent.mkdir(parents=True)
            outcome.write_bytes(json_bytes(self.o))
            with patch('pmaf.live_outcomes.validate_outcome',return_value=self.o):
                export_scores(dataset,root,plan,clock=lambda:'2026-11-09T10:02:00Z')
            with (root/'analysis/rows.csv').open(newline='') as f: rows=list(csv.DictReader(f))
            self.assertEqual(rows[0]['resolution_status'],'unresolved')
            scored=next(r for r in rows if r['question_id']=='q2' and r['model_config_id']=='model')
            self.assertEqual(scored['score_status'],'scored')
            self.assertAlmostEqual(float(scored['brier_score']),.49)
            self.assertIn('outcome',scored)

    def setUp(self):
        self.q=dict(question_id='q',threshold=2,scale=2,forecast_format='binary_probability',
            time=dict(presentation_utc='2026-11-02T10:00:00Z',submission_deadline_utc='2026-11-02T12:00:00Z',
                      release_utc='2026-11-09T10:00:00Z',scoring_deadline_utc='2026-11-10T10:00:00Z'))
        self.s=dict(value=.7,started_at_utc='2026-11-02T10:00:01Z',received_at_utc='2026-11-02T10:05:00Z')
        self.o=dict(value=2,initial_publication_utc='2026-11-09T10:00:00Z',resolved_at_utc='2026-11-09T10:01:00Z')
    def score(self,stamp='2026-11-09T10:02:00Z'):
        return score_submission(self.q,self.s,self.o,stamp,'2026-12-08T00:00:00Z')
    def test_equality_brier_and_scaled_error(self):
        self.assertAlmostEqual(self.score()['brier_score'],.49)
        self.q['forecast_format']='point_conditional_mean';self.s['value']=4
        self.assertEqual(self.score()['normalized_squared_error'],1)
    def test_missing_is_null_and_early_release_invalidates(self):
        self.o=None
        self.assertIsNone(self.score()['brier_score'])
        self.o=dict(value=2,initial_publication_utc='2026-11-02T10:05:00Z',resolved_at_utc='2026-11-09T10:01:00Z')
        self.assertEqual(self.score()['score_reason'],'not_before_publication')
    def test_late_score_remains_supplement(self):
        self.assertEqual(self.score('2026-11-11T10:00:00Z')['score_scope'],'supplement')

    def test_export_recovers_held_assignment_and_flags_tampering(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            dataset = root/'dataset'
            dataset.mkdir()
            identity = dict(experiment_id='experiment', question_id='q', model_config_id='model',
                            repetition=1, dataset_manifest_sha256='manifest')
            assignment = dict(identity, run_id='original', time=self.q['time'],
                              forecast_format=self.q['forecast_format'])
            plan = dict(dataset_manifest_sha256='manifest', assignments=[assignment],
                        baseline_records=[dict(question_id='q', method='baseline')])
            (dataset/'questions.json').write_bytes(json_bytes([dict(self.q, target_id='target')]))
            (dataset/'experiment.json').write_bytes(json_bytes(dict(
                repetitions_planned=1, end_utc='2026-12-08T00:00:00Z')))
            original = root/'dispatch/assignments/original/dispatch_receipt.json'
            original.parent.mkdir(parents=True)
            original.write_bytes(json_bytes(dict(status='held')))
            retry = root/'amendments/retry/original'
            retry.mkdir(parents=True)
            raw = json_bytes(dict(self.s, identity=identity))
            (retry/'submission.json').write_bytes(raw)
            (retry/'receipt.json').write_bytes(json_bytes(dict(
                status='received', retry_of='original', submission_sha256=digest(raw),
                at_utc='2026-11-02T10:06:00Z')))
            clock = lambda: '2026-11-09T10:02:00Z'
            self.assertEqual(export_scores(dataset, root, plan, clock=clock), {})
            self.assertEqual(read_json(root/'analysis/rows.json')[0]['submission_status'], 'accepted')
            self.assertEqual(read_json(original)['status'], 'held')
            (retry/'submission.json').write_bytes(json_bytes(dict(self.s, identity=identity, value=.9)))
            self.assertEqual(export_scores(dataset, root, plan, clock=clock),
                             {'invalid_retry_submission': 1, 'assignment_requires_review': 1})
            self.assertEqual(read_json(root/'analysis/rows.json')[0]['submission_status'], 'unsubmitted')
