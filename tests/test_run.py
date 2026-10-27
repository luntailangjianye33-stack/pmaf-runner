import unittest
from unittest.mock import patch

import test_store as storage_tests
from pmaf.accounts import json_bytes
from pmaf.build import manifest
from pmaf.configuration import read_json
from pmaf.providers.http import HttpTransport
from pmaf.providers.mock import MockTransport, SimulationClock
from pmaf.run import run_mock
from pmaf.store import IntegrityError


class Run(unittest.TestCase):
    setUp = storage_tests.SubmissionStore.setUp
    at = storage_tests.SubmissionStore.at

    def execute(self, **kwargs):
        return run_mock(self.exp, self.qids[0], "openai-sol", **kwargs)

    def receipt(self, run_id=None):
        return read_json(
            self.store.runpath(run_id or self.run, "attempts/0001/receipt.json")
        )

    def test_all_six_slots_roundtrip_without_network_or_qb_changes(self):
        before = manifest(self.exp / "qb")
        slots = read_json(self.exp / "protocol/models.lock.json")["models"]
        runs = []
        with patch("socket.socket", side_effect=AssertionError("Network prohibited")):
            for model in slots:
                result = run_mock(self.exp, self.qids[0], model["config_id"])
                self.assertEqual(result["status"], "accepted")
                receipt = self.receipt(result["run_id"])
                self.assertEqual(receipt["schema_version"], "0.4.0")
                self.assertEqual(receipt["exchange"]["provider"], model["provider"])
                self.assertTrue(receipt["exchange"]["api_model_id"].startswith("mock-"))
                self.assertEqual(
                    receipt["response"]["usage"],
                    {"input_tokens": 100, "output_tokens": 10},
                )
                self.assertEqual(receipt["response"]["cost_jpy"], 0)
                runs.append(result["run_id"])
        self.assertEqual(len(set(runs)), 6)
        self.assertEqual(
            self.store.reconcile(workers_stopped=True)["unindexed_files"], []
        )
        self.assertEqual(before, manifest(self.exp / "qb"))

    def test_invalid_answer_not_reasked(self):
        clock = SimulationClock(self.t)
        mock = MockTransport(clock, scenario="invalid")
        result = self.execute(clock=clock, transport=mock)
        self.assertEqual(result["status"], "invalid")
        with self.assertRaises(ValueError):
            self.execute(clock=clock, transport=mock, retry=True)
        self.assertEqual(mock.calls, 1)

    def test_incomplete_valid_json_is_invalid_and_retained(self):
        self.assertEqual(self.execute(scenario="incomplete")["status"], "invalid")
        record = self.receipt()
        self.assertEqual(record["decision"]["reason"], "incomplete_or_refused")
        self.assertEqual(
            self.store.runpath(self.run, "attempts/0001/answer.txt").read_text(),
            '{"value":0.5}',
        )
        self.store.reconcile(workers_stopped=True)

    def test_http_error_body_is_archived_without_retry(self):
        self.assertEqual(self.execute(scenario="http_error")["status"], "invalid")
        record = self.receipt()
        self.assertEqual(record["exchange"]["http_status"], 429)
        self.assertEqual(record["decision"]["reason"], "http_error")
        self.assertIn(
            b"synthetic rate limit",
            self.store.runpath(self.run, "attempts/0001/response.bin").read_bytes(),
        )
        self.store.reconcile(workers_stopped=True)

    def test_lost_response_stays_uncertain(self):
        self.assertEqual(self.execute(scenario="lost")["status"], "uncertain")
        with self.assertRaises(ValueError):
            self.execute(retry=True)
        self.store.reconcile(workers_stopped=True)

    def test_partial_response_stays_uncertain_and_is_checked(self):
        self.assertEqual(self.execute(scenario="partial")["status"], "uncertain")
        path = self.store.runpath(self.run, "attempts/0001/response.bin")
        self.assertEqual(path.read_bytes(), b'{"partial":')
        self.assertEqual(
            self.store.reconcile(workers_stopped=True)["unindexed_files"], []
        )
        path.write_bytes(b"changed")
        with self.assertRaises(IntegrityError):
            self.store.reconcile(workers_stopped=True)

    def test_not_sent_can_be_retried_only_explicitly(self):
        self.assertEqual(self.execute(scenario="not_sent")["status"], "transport_error")
        with self.assertRaises(ValueError):
            self.execute()
        result = self.execute(retry=True)
        self.assertEqual(result["status"], "accepted")
        self.assertEqual(len(result["attempts"]), 2)
        self.store.reconcile(workers_stopped=True)

    def test_start_outside_window_never_calls_provider(self):
        clock = SimulationClock(self.c)
        mock = MockTransport(clock)
        with self.assertRaises(ValueError):
            self.execute(clock=clock, transport=mock)
        self.assertEqual(mock.calls, 0)

    def test_late_receipt_is_saved_as_invalid(self):
        clock = SimulationClock(self.at(hours=2, seconds=-1))
        self.assertEqual(
            self.execute(clock=clock, delay_seconds=2)["status"], "invalid"
        )
        self.assertEqual(self.receipt()["decision"]["reason"], "after_deadline")

    def test_real_transport_cannot_bypass_prototype_gate(self):
        with self.assertRaises(ValueError):
            self.execute(transport=HttpTransport(enable_paid_calls=True))

    def test_wire_metadata_corruption_is_detected(self):
        self.execute()
        path = self.store.runpath(self.run, "attempts/0001/receipt.json")
        record = read_json(path)
        record["exchange"]["wire_request"]["model"] = "changed"
        data = json_bytes(record)
        path.write_bytes(data)
        # Simulate an orphan receipt recovered before a DB hash was committed.
        with self.store.db:
            self.store.db.execute(
                "UPDATE attempts SET receipt_sha256=NULL WHERE run_id=?", (self.run,)
            )
        with self.assertRaises(IntegrityError):
            self.store.reconcile(workers_stopped=True)


if __name__ == "__main__":
    unittest.main()
