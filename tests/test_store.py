import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

from pmaf.accounts import digest, json_bytes
from pmaf.build import manifest
from pmaf.configuration import loads, utc_time
from pmaf.store import Store, IntegrityError, assess

FIXTURES = Path(__file__).parent / "fixtures"


class SubmissionStore(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.exp = Path(self.temp.name)
        shutil.copytree(FIXTURES / "reader_qb", self.exp / "qb")
        shutil.copytree(FIXTURES / "reader_protocol", self.exp / "protocol")
        models = self.exp / "protocol/models.lock.json"
        runtime = {
            "schema_version": "0.2.0",
            "experiment_id": "pmaf_step1_test",
            "mode": "preview",
            "paid_execution_enabled": False,
            "qb_path": "qb",
            "qb_manifest_sha256": digest((self.exp / "qb/manifest.json").read_bytes()),
            "models_path": "protocol/models.lock.json",
            "models_sha256": digest(models.read_bytes()),
            "clock_mode": "account_schedule",
        }
        (self.exp / "protocol/runtime.json").write_bytes(json_bytes(runtime))
        self.store = Store(self.exp, simulation=True)
        self.addCleanup(lambda: self.store.close())
        self.qids = sorted(
            p.parent.name for p in (self.exp / "qb").glob("accounts/*/account.json")
        )
        self.run = self.store.register(self.qids[0], "openai-sol")
        self.request = self.store.request(self.run)
        self.body = loads(self.request["payload"]["messages"][1]["content"])
        self.t = self.body["schedule"]["presentation_utc"]
        self.c = self.body["schedule"]["submission_deadline_utc"]

    def at(self, hours=0, seconds=0):
        return (
            (utc_time(self.t) + timedelta(hours=hours, seconds=seconds))
            .isoformat()
            .replace("+00:00", "Z")
        )

    def receive(self, text='{"value":0.4}', received=None, attempt=1, **kwargs):
        return self.store.finish_attempt(
            self.run,
            attempt,
            received_at_utc=received or self.at(seconds=10),
            raw_response=b'{"provider":"mock","body":' + text.encode() + b"}",
            answer_text=text,
            **kwargs,
        )

    def test_roundtrip_keeps_raw_usage_identity_and_qb_unchanged(self):
        before = manifest(self.exp / "qb")
        with patch("socket.socket", side_effect=AssertionError("network forbidden")):
            self.store.start_attempt(self.run, self.t)
            self.receive(
                provider_request_id="simulation-001",
                usage={"input_tokens": 100, "output_tokens": 5},
                cost_jpy=0,
            )
            report = self.store.reconcile(workers_stopped=True)
        self.assertEqual(report["receipts"], 1)
        self.assertEqual(report["unindexed_files"], [])
        self.assertEqual(self.store.summary(self.run)["value"], 0.4)
        receipt = json.loads(
            self.store.runpath(self.run, "attempts/0001/receipt.json").read_text()
        )
        self.assertEqual(receipt["response"]["provider_request_id"], "simulation-001")
        self.assertEqual(receipt["response"]["usage"]["input_tokens"], 100)
        self.assertEqual(before, manifest(self.exp / "qb"))

    def test_missing_recheck_preserves_first_observation(self):
        self.store.mark_missing(self.run, self.at(hours=2, seconds=1))
        path = self.store.runpath(self.run, "closure.json")
        first = path.read_bytes()
        self.store.mark_missing(self.run, self.at(hours=3))
        self.assertEqual(path.read_bytes(), first)
        self.assertEqual(self.store.summary(self.run)["status"], "missing")
        self.assertEqual(self.store.reconcile(workers_stopped=True)["missing"], 1)

    def test_missing_recheck_detects_changed_closure(self):
        self.store.mark_missing(self.run, self.at(hours=2, seconds=1))
        path = self.store.runpath(self.run, "closure.json")
        record = loads(path.read_text(encoding="utf-8"))
        record["checked_at_utc"] = self.at(hours=3)
        path.write_bytes(json_bytes(record))
        with self.assertRaises(IntegrityError):
            self.store.mark_missing(self.run, self.at(hours=3))

    def test_deeply_nested_answer_is_saved_as_invalid(self):
        answer = "[" * 10000 + "0" + "]" * 10000
        self.store.start_attempt(self.run, self.t)
        decision = self.receive(answer)
        self.assertEqual(decision["status"], "invalid")
        self.assertEqual(decision["reason"], "invalid_json")
        saved = self.store.runpath(self.run, "attempts/0001/answer.txt")
        self.assertEqual(saved.read_text(encoding="utf-8"), answer)
        self.assertEqual(self.store.reconcile(workers_stopped=True)["receipts"], 1)

    def test_concurrent_start_claims_exactly_one_attempt(self):
        barrier = Barrier(2)

        def claim():
            worker = Store(self.exp, simulation=True)
            try:
                barrier.wait(timeout=10)
                try:
                    return worker.start_attempt(self.run, self.t)
                except ValueError:
                    return "blocked"
            finally:
                worker.close()

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: claim(), range(2)))
        self.assertCountEqual(results, [1, "blocked"])
        self.assertEqual(len(self.store.summary(self.run)["attempts"]), 1)

    def test_point_and_binary_contracts(self):
        for qid in self.qids:
            run = self.store.register(qid, "openai-sol")
            req = self.store.request(run)
            contract = loads(req["payload"]["messages"][1]["content"])[
                "response_contract"
            ]
            value = -10 if contract["minimum"] is None else 0.5
            decision = assess(
                req, json.dumps({"value": value}), self.t, self.at(seconds=1)
            )
            self.assertEqual(decision["status"], "accepted")

    def test_rejects_bad_json_numeric_values_and_extra_fields(self):
        invalid = [
            "not json",
            '{"value":0.2,"value":0.3}',
            '{"value":NaN}',
            '{"value":Infinity}',
            '{"value":1e999}',
            '{"value":true}',
            '{"value":"0.4"}',
            "[]",
            '{"value":null}',
            '{"value":0.4,"why":"x"}',
            '```json\n{"value":0.4}\n```',
        ]
        for text in invalid:
            with self.subTest(text=text):
                self.assertEqual(
                    assess(self.request, text, self.t, self.at(seconds=1))["status"],
                    "invalid",
                )
        binary = next(
            self.store.request(self.store.register(q, "openai-sol"))
            for q in self.qids
            if loads(
                self.store.request(self.store.register(q, "openai-sol"))["payload"][
                    "messages"
                ][1]["content"]
            )["response_contract"]["maximum"]
            == 1
        )
        for v in (-0.01, 1.01):
            self.assertEqual(
                assess(binary, json.dumps({"value": v}), self.t, self.at(seconds=1))[
                    "reason"
                ],
                "out_of_range",
            )

    def test_deadline_is_inclusive_and_late_response_is_retained(self):
        self.assertEqual(
            assess(self.request, '{"value":0.4}', self.t, self.c)["status"], "accepted"
        )
        self.store.start_attempt(self.run, self.t)
        result = self.receive(received=self.at(hours=2, seconds=1))
        self.assertEqual(result["reason"], "after_deadline")
        self.assertTrue(
            self.store.runpath(self.run, "attempts/0001/response.bin").exists()
        )
        self.assertIsNone(self.store.summary(self.run)["value"])

    def test_early_receipt_and_actual_publication(self):
        self.assertEqual(
            assess(self.request, '{"value":0.4}', self.t, self.at(seconds=-1))[
                "reason"
            ],
            "invalid_receipt_time",
        )
        self.store.start_attempt(self.run, self.t)
        self.assertEqual(
            self.receive(actual_release_utc=self.at(seconds=10))["reason"],
            "not_before_publication",
        )

    def test_start_outside_window_and_live_mode_blocked(self):
        for at in (self.at(seconds=-1), self.c):
            with self.assertRaises(ValueError):
                self.store.start_attempt(self.run, at)
        with self.assertRaises(ValueError):
            Store(self.exp, simulation=False)

    def test_register_idempotence_and_repetition_separation(self):
        self.assertEqual(self.run, self.store.register(self.qids[0], "openai-sol"))
        self.assertNotEqual(
            self.run, self.store.register(self.qids[0], "openai-sol", 2)
        )
        self.assertNotEqual(
            self.run, self.store.register(self.qids[0], "anthropic-sonnet")
        )

    def test_concurrent_second_start_is_blocked(self):
        other = Store(self.exp, simulation=True)
        try:
            self.store.start_attempt(self.run, self.t)
            with self.assertRaises(ValueError):
                other.start_attempt(self.run, self.t)
        finally:
            other.close()

    def test_repeat_finish_identical_is_idempotent_conflict_is_rejected(self):
        self.store.start_attempt(self.run, self.t)
        self.receive()
        before = self.store.runpath(self.run, "attempts/0001/response.bin").read_bytes()
        self.receive()
        with self.assertRaises(IntegrityError):
            self.receive('{"value":0.9}')
        self.assertEqual(
            before,
            self.store.runpath(self.run, "attempts/0001/response.bin").read_bytes(),
        )

    def test_complete_receipt_survives_database_commit_interruption(self):
        self.store.start_attempt(self.run, self.t)
        with patch.object(
            self.store, "_index_receipt", side_effect=RuntimeError("simulated crash")
        ):
            with self.assertRaises(RuntimeError):
                self.receive()
        self.assertEqual(self.store.summary(self.run)["status"], "in_flight")
        self.store.close()
        self.store = Store(self.exp, simulation=True)
        self.store.reconcile(workers_stopped=True)
        self.assertEqual(self.store.summary(self.run)["status"], "accepted")

    def test_partial_files_become_uncertain_and_never_auto_retry(self):
        self.store.start_attempt(self.run, self.t)
        raw = self.store.runpath(self.run, "attempts/0001/response.bin")
        raw.write_bytes(b"partial raw response")
        report = self.store.reconcile(workers_stopped=True)
        self.assertEqual(report["uncertain"], 1)
        self.assertEqual(len(report["unindexed_files"]), 1)
        with self.assertRaises(ValueError):
            self.store.start_attempt(self.run, self.t, retry=True)
        with self.assertRaises(IntegrityError):
            self.receive()
        self.assertEqual(raw.read_bytes(), b"partial raw response")

    def test_unindexed_start_is_recovered_without_resending(self):
        self.store.start_attempt(self.run, self.t)
        with self.store.db:
            self.store.db.execute("DELETE FROM attempts")
        with self.assertRaises(IntegrityError):
            self.store.start_attempt(self.run, self.t)
        self.assertEqual(self.store.reconcile(workers_stopped=True)["uncertain"], 1)

    def test_unindexed_request_is_recovered(self):
        with self.store.db:
            self.store.db.execute("DELETE FROM jobs")
        self.assertEqual(self.store.reconcile(workers_stopped=True)["runs"], 1)
        self.assertEqual(self.store.summary(self.run)["status"], "pending")

    def test_missing_raw_file_is_detected(self):
        self.store.start_attempt(self.run, self.t)
        self.receive()
        self.store.runpath(self.run, "attempts/0001/response.bin").unlink()
        with self.assertRaises(IntegrityError):
            self.store.reconcile(workers_stopped=True)

    def test_changed_answer_or_ledger_receipt_is_detected(self):
        self.store.start_attempt(self.run, self.t)
        self.receive()
        self.store.runpath(self.run, "attempts/0001/answer.txt").write_bytes(
            b'{"value":0.9}'
        )
        with self.assertRaises(IntegrityError):
            self.store.reconcile(workers_stopped=True)

    def test_missing_is_null_not_zero_and_not_invalid(self):
        with self.assertRaises(ValueError):
            self.store.mark_missing(self.run, self.c)
        self.store.mark_missing(self.run, self.at(hours=2, seconds=1))
        summary = self.store.summary(self.run)
        self.assertEqual(summary["status"], "missing")
        self.assertIsNone(summary["value"])
        with self.assertRaises(ValueError):
            self.store.start_attempt(self.run, self.t)
        self.assertEqual(self.store.reconcile(workers_stopped=True)["missing"], 1)

    def test_late_inflight_receipt_retains_deadline_missing_snapshot(self):
        self.store.start_attempt(self.run, self.t)
        self.store.mark_missing(self.run, self.at(hours=2, seconds=1))
        self.receive(received=self.at(hours=2, seconds=2))
        summary = self.store.summary(self.run)
        self.assertEqual(summary["status"], "invalid")
        self.assertTrue(summary["deadline_missing_recorded"])
        self.store.reconcile(workers_stopped=True)

    def test_invalid_answer_cannot_be_retried_for_better_answer(self):
        self.store.start_attempt(self.run, self.t)
        self.receive("not json")
        with self.assertRaises(ValueError):
            self.store.start_attempt(self.run, self.t, retry=True)
        with self.assertRaises(ValueError):
            self.store.mark_missing(self.run, self.at(hours=2, seconds=1))

    def test_retry_requires_explicit_confirmed_not_sent_failure(self):
        self.store.start_attempt(self.run, self.t)
        with self.assertRaises(ValueError):
            self.store.finish_attempt(
                self.run, 1, status="transport_error", error="timeout"
            )
        self.store.finish_attempt(
            self.run,
            1,
            status="transport_error",
            error="mock: rejected locally before sending",
            confirmed_not_sent=True,
        )
        with self.assertRaises(ValueError):
            self.store.start_attempt(self.run, self.t)
        second = self.store.start_attempt(self.run, self.at(seconds=1), retry=True)
        self.assertEqual(second, 2)
        self.receive(attempt=second)
        self.assertEqual(len(self.store.summary(self.run)["attempts"]), 2)
        self.assertEqual(self.store.reconcile(workers_stopped=True)["receipts"], 2)

    def test_uncertain_failure_remains_unsubmitted(self):
        self.store.start_attempt(self.run, self.t)
        self.store.finish_attempt(
            self.run, 1, status="uncertain", error="mock: delivery unknown"
        )
        with self.assertRaises(ValueError):
            self.store.start_attempt(self.run, self.t, retry=True)
        self.assertIsNone(self.store.summary(self.run)["value"])

    def test_reconcile_requires_stopped_workers_and_preserves_unknown_files(self):
        unknown = self.exp / "submissions/orphan.txt"
        unknown.write_text("unrecognized", encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.reconcile()
        report = self.store.reconcile(workers_stopped=True)
        self.assertIn(
            "submissions/orphan.txt",
            [p.replace("\\", "/") for p in report["unindexed_files"]],
        )
        self.assertTrue(unknown.exists())

    def test_paths_cannot_enter_qb(self):
        with self.assertRaises(IntegrityError):
            self.store.path("submissions/../qb/test")
        with self.assertRaises(ValueError):
            self.store.runpath("../qb", "request.json")

    def test_ledger_schema_version_is_checked(self):
        self.assertEqual(self.store.db.execute("PRAGMA user_version").fetchone()[0], 1)
        self.store.db.execute("PRAGMA user_version=999")
        with self.assertRaises(IntegrityError):
            Store(self.exp, simulation=True)
        self.store.db.execute("PRAGMA user_version=1")

    def test_finite_integer_beyond_sqlite_integer_range(self):
        point = next(
            q
            for q in self.qids
            if loads(
                self.store.request(self.store.register(q, "openai-sol"))["payload"][
                    "messages"
                ][1]["content"]
            )["response_contract"]["maximum"]
            is None
        )
        self.run = self.store.register(point, "openai-sol")
        self.store.start_attempt(self.run, self.t)
        self.receive(json.dumps({"value": 10**30}))
        self.assertEqual(self.store.summary(self.run)["status"], "accepted")
        self.store.reconcile(workers_stopped=True)

    def test_abrupt_process_exit_after_receipt_before_database_commit(self):
        self.store.start_attempt(self.run, self.t)
        script = """
import os, sys
from pmaf.store import Store
s = Store(sys.argv[1], simulation=True)
s._index_receipt = lambda *args: os._exit(17)
s.finish_attempt(sys.argv[2], 1, received_at_utc=sys.argv[3],
                 raw_response=b'{"value":0.4}', answer_text='{"value":0.4}')
"""
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                script,
                str(self.exp),
                self.run,
                self.at(seconds=10),
            ],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(child.returncode, 17, child.stderr)
        self.store.close()
        self.store = Store(self.exp, simulation=True)
        self.assertEqual(self.store.reconcile(workers_stopped=True)["receipts"], 1)
        self.assertEqual(self.store.summary(self.run)["status"], "accepted")

    def test_damaged_failure_record_prevents_retry(self):
        self.store.start_attempt(self.run, self.t)
        self.store.finish_attempt(
            self.run,
            1,
            status="transport_error",
            error="simulation: not sent",
            confirmed_not_sent=True,
        )
        self.store.runpath(self.run, "attempts/0001/receipt.json").write_bytes(b"{}")
        with self.assertRaises(IntegrityError):
            self.store.start_attempt(self.run, self.t, retry=True)

    def test_unindexed_receipt_prevents_incorrect_missing_classification(self):
        self.store.start_attempt(self.run, self.t)
        with patch.object(
            self.store, "_index_receipt", side_effect=RuntimeError("crash")
        ):
            with self.assertRaises(RuntimeError):
                self.receive()
        with self.assertRaises(IntegrityError):
            self.store.mark_missing(self.run, self.at(hours=2, seconds=1))


if __name__ == "__main__":
    unittest.main()
