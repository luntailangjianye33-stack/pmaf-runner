import copy
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from pmaf.preflight import assess_sources, check, official_source
from pmaf.configuration import read_json


class Preflight(unittest.TestCase):
    def setUp(self):
        self.a = {
            "calendar_package_id": "123",
            "dataset": "test_dataset",
            "series_key": {"geo": "EU27_2020", "unit": "PC"},
            "reference_month": "2026-09",
            "release_target_id": "test",
            "time": {"scheduled_release_utc": "2026-11-13T10:00:00Z"},
        }
        self.events = [
            {
                "recordid": "123",
                "start": "2026-11-13T10:00:00Z",
                "allDay": False,
                "preliminary": False,
                "datasetCodes": "test_dataset",
                "period": "September 2026",
            }
        ]
        self.data = {
            "class": "dataset",
            "version": "2.0",
            "id": ["geo", "unit", "time"],
            "size": [1, 1, 2],
            "dimension": {
                key: {"category": {"index": val}}
                for key, val in {
                    "geo": {"EU27_2020": 0},
                    "unit": {"PC": 0},
                    "time": {"2026-08": 0, "2026-09": 1},
                }.items()
            },
            "value": {"0": 6.1},
        }
        self.now = "2026-11-06T10:00:00Z"

    def test_exact_matching_schedule_and_absence_in_series(self):
        self.assertIsNone(assess_sources(self.a, self.events, self.data, self.now))

    def test_schedule_change_and_day_only_hold(self):
        for changes, reason in (
            ({"allDay": True}, "exact_release_time_unverified"),
            ({"start": "2026-11-13T11:00:00Z"}, "release_schedule_changed"),
            ({"period": "October 2026"}, "calendar_reference_period_mismatch"),
        ):
            e = [dict(self.events[0], **changes)]
            self.assertEqual(assess_sources(self.a, e, self.data, self.now), reason)

    def test_already_published_and_missing_history_hold(self):
        self.data["value"]["1"] = 6.0
        self.assertEqual(
            assess_sources(self.a, self.events, self.data, self.now),
            "target_or_later_value_already_available",
        )
        self.data["value"] = {}
        self.assertEqual(
            assess_sources(self.a, self.events, self.data, self.now),
            "statistics_history_empty",
        )

    def test_index_corruption_cannot_look_like_absence(self):
        self.data["dimension"]["time"]["category"]["index"]["2026-09"] = 9
        self.assertEqual(
            assess_sources(self.a, self.events, self.data, self.now),
            "statistics_indices_invalid",
        )

    def test_failed_acquisition_leaves_held_record(self):
        spec = {
            "kind": "official",
            "calendar_url": "https://ec.europa.eu/eurostat/o/calendars/eventsJson",
            "statistics_url": "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/test_dataset",
        }
        with (
            TemporaryDirectory() as name,
            patch("pmaf.preflight.fetch", side_effect=OSError("offline")),
        ):
            record, path = check(name, self.a, spec, self.now)
            self.assertEqual(record["status"], "held")
            self.assertEqual(read_json(Path(name) / path), record)

    def test_unapproved_sources_rejected(self):
        for url in (
            "http://ec.europa.eu/eurostat/",
            "https://ec.europa.eu.evil.example/eurostat/",
            "https://other.example/eurostat/",
        ):
            with self.assertRaises(ValueError):
                official_source(url, "/eurostat/")
