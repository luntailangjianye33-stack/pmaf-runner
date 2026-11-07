import unittest
from pmaf.live_outcomes import score_submission


class LiveScoring(unittest.TestCase):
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
