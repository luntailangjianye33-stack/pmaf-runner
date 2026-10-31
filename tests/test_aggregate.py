import unittest
from pmaf.aggregate import summarize


class Aggregation(unittest.TestCase):
    def row(self, model, question, loss=.25, **kwargs):
        r = dict(model_config_id=model, question_id=question, repetition=1,
                 format='binary_probability', submission_status='accepted',
                 resolution_status='resolved', score_status='scored', score_scope='primary',
                 received_at_utc='2026-11-01T00:00:00Z',
                 resolved_at_utc='2026-11-02T00:00:00Z',
                 scored_at_utc='2026-11-02T01:00:00Z', brier_score=loss)
        return dict(r, **kwargs)

    def test_common_set_deadline_missing_and_denominators(self):
        rows = [self.row('a', 'q1', .1), self.row('b', 'q1', .4),
                self.row('a', 'q2', .9), self.row('b', 'q2', scored_at_utc='2026-11-04T00:00:00Z'),
                self.row('a', 'q3', submission_status='unsubmitted'),
                self.row('b', 'q3', resolution_status='unresolved')]
        g = summarize(rows, deadline_utc='2026-11-03T00:00:00Z')['groups'][0]
        self.assertEqual(g['common_question_ids'], ['q1'])
        self.assertEqual(g['forecasters']['a']['mean_loss'], .1)
        self.assertEqual(g['forecasters']['b']['mean_loss'], .4)
        self.assertEqual(g['forecasters']['b']['scoring_rate'], 1/3)

    def test_empty_intersection_and_separate_repetitions(self):
        rows = [self.row('a', 'q1'), self.row('b', 'q1', score_scope='supplement'),
                self.row('a', 'q1', .8, repetition=2), self.row('b', 'q1', .2, repetition=2)]
        groups = summarize(rows, deadline_utc='2026-11-03T00:00:00Z')['groups']
        self.assertIsNone(groups[0]['forecasters']['a']['mean_loss'])
        self.assertEqual(groups[1]['forecasters']['a']['mean_loss'], .8)
        with self.assertRaises(ValueError):
            summarize(rows + [rows[0]], deadline_utc='2026-11-03T00:00:00Z')

    def test_empty_assignments(self):
        self.assertEqual(summarize([], deadline_utc='2026-11-03T00:00:00Z')['groups'], [])
