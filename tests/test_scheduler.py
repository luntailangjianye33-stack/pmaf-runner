import unittest
import threading
import time
import io
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from zoneinfo import ZoneInfo

import test_store as storage_tests
import test_outcomes as outcome_tests
from pmaf.accounts import digest, json_bytes
from pmaf.configuration import read_json, utc_time
from pmaf.scheduler import Scheduler, default_settings, RunnerLock
from pmaf.cli import main as cli


class Scheduling(unittest.TestCase):
    setUp = storage_tests.SubmissionStore.setUp
    at = storage_tests.SubmissionStore.at
    account = outcome_tests.Outcomes.account
    fixture = outcome_tests.Outcomes.fixture

    def prepare(self, **overrides):
        config = default_settings(self.exp)
        config.update(overrides)
        path = self.exp / "protocol/scheduler.json"
        path.write_bytes(json_bytes(config))
        s = Scheduler(self.exp)
        self.addCleanup(s.close)
        s.plan()
        return s

    def test_plan_idempotent_preserves_all_denominators(self):
        s = self.prepare()
        before = s.status()["events"]
        s.plan()
        self.assertEqual(s.status()["events"], before)
        self.assertEqual(before["presentation"]["pending"], 36)
        self.assertEqual(before["deadline"]["pending"], 36)
        self.assertEqual(before["outcome"]["pending"], 1)

    def test_unverified_preflight_holds_without_sending(self):
        s = self.prepare()
        s.tick(self.t)
        self.assertEqual(s.status()["budget"]["spent_micros"], 0)
        self.assertEqual(s.status()["events"]["presentation"]["held"], 36)
        self.assertEqual(
            self.store.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 0
        )

    def ready(self, **overrides):
        fixture = {
            "mode": "simulation",
            "calendar": "unchanged",
            "publication": "not_found",
        }
        p = self.exp / "protocol/preflight-fixture.json"
        p.write_bytes(json_bytes(fixture))
        return self.prepare(
            preflight={
                "kind": "fixture",
                "path": "protocol/preflight-fixture.json",
                "sha256": digest(p.read_bytes()),
            },
            **overrides,
        )

    def test_before_on_and_after_window_and_no_duplicate(self):
        s = self.ready()
        s.tick(self.at(seconds=-1))
        self.assertEqual(s.status()["events"]["presentation"]["pending"], 36)
        s.tick(self.t)
        self.assertEqual(s.status()["events"]["presentation"]["completed"], 36)
        n = self.store.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0]
        s.recover()
        s.tick(self.at(seconds=5))
        self.assertEqual(
            self.store.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], n
        )
        self.assertEqual(s.status()["budget"]["reserved_micros"], 0)

    def test_missed_presentation_is_not_sent_late(self):
        s = self.ready()
        s.tick(self.at(seconds=61))
        self.assertEqual(s.status()["events"]["presentation"]["expired"], 36)
        s.tick(self.at(hours=2, seconds=1))
        self.assertEqual(s.status()["events"]["deadline"]["completed"], 36)
        self.assertEqual(
            self.store.db.execute("SELECT COUNT(*) FROM closures").fetchone()[0], 36
        )

    def test_only_confirmed_not_sent_is_retried(self):
        s = self.ready(mock_scenarios=["not_sent", "normal"])
        s.tick(self.t)
        self.assertEqual(s.status()["events"]["presentation"]["pending"], 36)
        s.tick(self.at(seconds=10))
        self.assertEqual(s.status()["events"]["presentation"]["completed"], 36)
        self.assertEqual(
            self.store.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 72
        )

    def test_lost_reply_is_not_retried_and_reservation_retained(self):
        s = self.ready(mock_scenarios=["lost", "normal"])
        s.tick(self.t)
        s.recover()
        s.tick(self.at(seconds=10))
        self.assertEqual(s.status()["events"]["presentation"]["uncertain"], 36)
        self.assertEqual(
            self.store.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 36
        )
        self.assertGreater(s.status()["budget"]["reserved_micros"], 0)

    def test_budget_is_atomic_across_workers(self):
        s = self.ready(
            budget_limit_micros=250,
            reserve_per_request_micros=100,
            mock_cost_micros=100,
        )
        s.tick(self.t)
        self.assertEqual(s.status()["events"]["presentation"]["completed"], 2)
        self.assertEqual(s.status()["events"]["presentation"]["budget_blocked"], 34)
        self.assertEqual(s.status()["budget"]["spent_micros"], 200)

    def test_recovery_preserves_uncertain_start(self):
        s = self.ready()
        self.store.start_attempt(self.run, self.t)
        s.recover()
        s.tick(self.t)
        self.assertEqual(len(self.store.summary(self.run)["attempts"]), 1)
        self.assertEqual(self.store.summary(self.run)["status"], "uncertain")

    def test_stop_and_exclusive_lock(self):
        s = self.ready()
        s.stop()
        s.tick(self.t)
        self.assertEqual(s.status()["events"]["presentation"]["pending"], 36)
        with RunnerLock(self.exp):
            with self.assertRaises(RuntimeError):
                with RunnerLock(self.exp):
                    pass

    def test_configuration_change_is_rejected(self):
        s = self.ready()
        p = self.exp / "protocol/scheduler.json"
        j = read_json(p)
        j["budget_limit_micros"] += 1
        p.write_bytes(json_bytes(j))
        with self.assertRaises(ValueError):
            s.tick(self.t)

    def test_real_execution_not_enabled_by_scheduler(self):
        with self.assertRaises(ValueError):
            self.prepare(mode="live")

    def test_dst_elapsed_time_uses_utc(self):
        z = ZoneInfo("Europe/Luxembourg")
        summer = datetime(2026, 10, 24, 11, tzinfo=z)
        winter = datetime(2026, 10, 26, 11, tzinfo=z)
        self.assertEqual(
            (
                winter.astimezone(timezone.utc) - summer.astimezone(timezone.utc)
            ).total_seconds(),
            49 * 3600,
        )
        first = datetime(2026, 10, 25, 2, 30, tzinfo=z, fold=0)
        second = first.replace(fold=1)
        self.assertEqual(
            (
                second.astimezone(timezone.utc) - first.astimezone(timezone.utc)
            ).total_seconds(),
            3600,
        )
        with self.assertRaises(ValueError):
            utc_time("2026-10-25T02:30:00")

    def test_invalid_normal_response_is_not_retried(self):
        s = self.ready(mock_scenarios=["invalid", "normal"])
        s.tick(self.t)
        s.tick(self.at(seconds=10))
        self.assertEqual(s.status()["events"]["presentation"]["invalid"], 36)
        self.assertEqual(
            self.store.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 36
        )

    def keep_one(self, scheduler):
        # Failure probes need one request; full denominator is tested separately.
        with scheduler.db:
            scheduler.db.execute(
                "UPDATE schedule_jobs SET state='completed' WHERE kind='presentation' AND ref<>?",
                (self.run,),
            )

    def test_retry_limit_and_restart(self):
        s = self.ready(mock_scenarios=["not_sent"])
        self.keep_one(s)
        for seconds in (0, 10, 20, 30):
            s.tick(self.at(seconds=seconds))
            s.recover()
        self.assertEqual(len(self.store.summary(self.run)["attempts"]), 3)
        self.assertEqual(
            s.db.execute(
                "SELECT state FROM schedule_jobs WHERE id=?", ("present:" + self.run,)
            ).fetchone()[0],
            "failed",
        )
        self.assertEqual(s.status()["budget"]["reserved_micros"], 0)

    def test_concurrency_bound(self):
        s = self.ready(max_workers=3)
        active = peak = 0
        lock = threading.Lock()

        def process(worker, job, clock):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
            time.sleep(0.02)
            worker.finish(job, clock(), "completed")
            with lock:
                active -= 1

        with patch.object(Scheduler, "process", process):
            s.tick(self.t)
        self.assertGreater(peak, 1)
        self.assertLessEqual(peak, 3)

    def test_stale_preflight_never_dispatches(self):
        s = self.ready()
        self.keep_one(s)
        old = self.at(seconds=-61)
        with patch(
            "pmaf.scheduler.check_preflight",
            return_value=(
                {"status": "clear", "reason": None, "checked_at_utc": old},
                "test",
            ),
        ):
            s.tick(self.t)
        self.assertEqual(self.store.summary(self.run)["status"], "pending")

    def test_cli_to_outcomes_scores_and_export(self):
        path, prov, url = self.fixture()
        target = self.account()["release_target_id"]
        s = self.ready(
            target_sources={
                target: {
                    "url": url,
                    "archive_path": path.name,
                    "provenance_path": prov.name,
                }
            }
        )
        with redirect_stdout(io.StringIO()):
            cli(["start", "--experiment", str(self.exp), "--once", "--at", self.t])
            cli(
                [
                    "start",
                    "--experiment",
                    str(self.exp),
                    "--once",
                    "--at",
                    self.at(hours=168, seconds=120),
                ]
            )
            result = cli(["check", "--experiment", str(self.exp)])
            exported = cli(
                [
                    "analyze",
                    "--experiment",
                    str(self.exp),
                    "--at",
                    self.at(hours=168, seconds=120),
                ]
            )
        self.assertEqual(result["events"]["outcome"]["completed"], 1)
        self.assertEqual(result["sqlite"], "ok")
        self.assertEqual(
            len(list((self.exp / "analysis/score_records").glob("*.json"))), 36
        )
        self.assertTrue((self.exp / "analysis/scores.csv").exists())

    def test_utc_claim_across_repeated_local_hour(self):
        s = self.ready()
        z = ZoneInfo("Europe/Luxembourg")
        first = (
            datetime(2026, 10, 25, 2, 30, tzinfo=z, fold=0)
            .astimezone(timezone.utc)
            .isoformat()
        )
        second = (
            datetime(2026, 10, 25, 2, 30, tzinfo=z, fold=1)
            .astimezone(timezone.utc)
            .isoformat()
        )
        with s.db:
            s.db.execute(
                "INSERT INTO schedule_jobs VALUES (?,?,?,?,?,?,?,0,NULL)",
                (
                    "dst",
                    "preflight",
                    next(iter(s.targets)),
                    second,
                    second,
                    "pending",
                    second,
                ),
            )
        self.assertIsNone(s.claim(first, set()))
        self.assertEqual(s.claim(second, set())["id"], "dst")
