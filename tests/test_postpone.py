import copy
import tempfile
import unittest
from pathlib import Path

from pmaf.build import dump
from pmaf.postpone import prepare, shifted, files


class Postponement(unittest.TestCase):
    def config(self):
        return {
            "collection": {"release_date_start_inclusive": "2026-10-27",
                           "release_date_end_inclusive": "2026-11-25"},
            "schedule": {"operating_start_utc": "2026-10-19T15:00:00Z",
                         "operating_end_utc": "2026-11-26T14:59:59Z",
                         "forecast_lead_hours": 168, "response_window_hours": 2,
                         "primary_scoring_allowance_hours": 24},
            "execution": {"freeze_deadline_local": "2026-10-19T23:59:59+09:00",
                          "paid_execution_enabled": True},
            "question_counts": {},
            "information": {"history_observations": 24, "standard_deviation_ddof": 1,
                            "prompt_language": "en", "web_search": False,
                            "external_tools": False, "cross_model_discussion": False},
        }

    def test_shift_preserves_original_and_durations(self):
        cfg = self.config()
        before = copy.deepcopy(cfg)
        new = shifted(cfg, 7, "new")
        self.assertEqual(cfg, before)
        self.assertEqual(new["schedule"]["operating_start_utc"], "2026-10-26T15:00:00Z")
        self.assertEqual(new["schedule"]["operating_end_utc"], "2026-12-03T14:59:59Z")
        self.assertEqual(new["collection"]["release_date_start_inclusive"], "2026-11-03")
        self.assertEqual(new["collection"]["release_date_end_inclusive"], "2026-12-02")
        self.assertEqual(new["schedule"]["forecast_lead_hours"], 168)
        self.assertFalse(new["execution"]["paid_execution_enabled"])
        for days in (0, -1, 1.5, True):
            with self.assertRaises(ValueError):
                shifted(cfg, days, "new")

    def test_archive_exact_no_answers_migrated_and_no_stale_calendar(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source, candidate, out = [root/x for x in ("source", "candidate", "out")]
            dump(source/"protocol/experiment_config.yaml", self.config())
            dump(source/"protocol/build_settings.json", {"bank_id": "old"})
            dump(source/"inputs/calendars/events.json", [{"start": "2026-11-05"}])
            dump(source/"inputs/calendars/events.json.provenance.json",
                 {"url": "https://example.org/events?start=old&end=old"})
            (source/"inputs/histories").mkdir()
            dump(source/"submissions/answer.json", {"value": 1})
            dump(candidate/"qb/example.json", {"value": 2})
            original = files(source)
            prepare(source, candidate, out, 7)
            self.assertEqual(files(source), original)
            self.assertEqual(files(out/"archive/build_source"), original)
            self.assertFalse((out/"build/submissions").exists())
            self.assertFalse((out/"build/inputs/calendars/events.json").exists())
            self.assertFalse((out/"build/qb").exists())
            with self.assertRaises(ValueError):
                prepare(source, candidate, out, 7)
            with self.assertRaises(ValueError):
                prepare(source, candidate, source/"nested", 7)
