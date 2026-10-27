import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pmaf.accounts import digest, inside, json_bytes, load_account, prepare_preview
from pmaf.build import manifest
from pmaf.configuration import loads, load_experiment, validate_record

FIXTURE = Path(__file__).parent / "fixtures/reader_qb"
PROTOCOL = Path(__file__).parent / "fixtures/reader_protocol"


class Accounts(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.exp = Path(self.temp.name)
        self.qb = self.exp / "qb"
        shutil.copytree(FIXTURE, self.qb)
        shutil.copytree(PROTOCOL, self.exp / "protocol")
        self.qid = sorted(self.qb.glob("accounts/*/account.json"))[0].parent.name
        self.pin = self.repin()

    def repin(self):
        meta = loads((self.qb / "manifest.json").read_text(encoding="utf-8"))
        meta["files"] = manifest(self.qb)
        (self.qb / "manifest.json").write_bytes(json_bytes(meta))
        return digest((self.qb / "manifest.json").read_bytes())

    def load(self):
        return load_account(self.qb, self.qid, expected_manifest_sha256=self.pin)

    def edit_account(self, edit):
        path = self.qb / "accounts" / self.qid / "account.json"
        value = loads(path.read_text(encoding="utf-8"))
        edit(value)
        path.write_bytes(json_bytes(value))
        self.pin = self.repin()

    def runtime(self):
        models = self.exp / "protocol/models.lock.json"
        value = {
            "schema_version": "0.2.0",
            "experiment_id": "pmaf_step1_test",
            "mode": "preview",
            "paid_execution_enabled": False,
            "qb_path": "qb",
            "qb_manifest_sha256": self.pin,
            "models_path": "protocol/models.lock.json",
            "models_sha256": digest(models.read_bytes()),
            "clock_mode": "account_schedule",
        }
        (self.exp / "protocol/runtime.json").write_bytes(json_bytes(value))

    def test_repeatable_preview_without_network_or_qb_writes(self):
        self.runtime()
        before = manifest(self.qb)
        with patch("socket.socket", side_effect=AssertionError("network forbidden")):
            first = prepare_preview(self.exp, self.qid, "openai-sol")
            second = prepare_preview(self.exp, self.qid, "openai-sol")
        self.assertEqual(json_bytes(first), json_bytes(second))
        self.assertEqual(before, manifest(self.qb))
        self.assertFalse(first["dispatch_allowed"])
        self.assertFalse(self.load()["account"]["execution_gate"]["enabled"])

    def test_model_and_repetition_identify_separate_runs_same_materials(self):
        self.runtime()
        first = prepare_preview(self.exp, self.qid, "openai-sol")
        other = prepare_preview(self.exp, self.qid, "anthropic-sonnet", 2)
        self.assertNotEqual(first["run_id"], other["run_id"])
        self.assertEqual(first["payload"], other["payload"])

    def test_payload_allowlist_excludes_management_and_fixture_metadata(self):
        self.edit_account(
            lambda a: a["resolution"].update(
                historical_fixture_evidence=[{"secret_test": "DO_NOT_SEND_FIXTURE"}]
            )
        )
        loaded = self.load()
        user = loads(loaded["payload"]["messages"][1]["content"])
        self.assertEqual(
            set(user),
            {
                "question",
                "materials",
                "individual_rules",
                "response_contract",
                "schedule",
            },
        )
        self.assertEqual(user["question"], loaded["account"]["question_en"])
        payload = json_bytes(loaded["payload"]).decode("utf-8")
        for forbidden in (
            "DO_NOT_SEND_FIXTURE",
            "prototype_not_frozen",
            "execution_gate",
            "検査",
            "UNVERIFIED",
        ):
            self.assertNotIn(forbidden, payload)

    def test_changed_history_rejected(self):
        (self.qb / "accounts" / self.qid / "data/history.csv").write_text(
            "changed", encoding="utf-8"
        )
        with self.assertRaisesRegex(ValueError, "changed"):
            self.load()

    def test_replacing_manifest_does_not_change_trusted_pin(self):
        path = self.qb / "accounts" / self.qid / "materials.md"
        path.write_text("changed", encoding="utf-8")
        self.repin()  # attacker changes local manifest, but runtime pin remains unchanged
        with self.assertRaisesRegex(ValueError, "manifest"):
            self.load()

    def test_unapproved_material_or_outside_path_rejected_even_if_repinned(self):
        for name in ("../../management/selection.json", "../../../outside.txt"):
            self.edit_account(lambda a: a.update(materials=["materials.md", name]))
            with self.assertRaisesRegex(ValueError, "material list"):
                self.load()
        with self.assertRaises(ValueError):
            inside(self.qb, "../outside")
        with self.assertRaises(ValueError):
            load_account(self.qb, "../outside", expected_manifest_sha256=self.pin)

    def test_missing_file_rejected(self):
        (self.qb / "accounts" / self.qid / "materials.md").unlink()
        with self.assertRaises(FileNotFoundError):
            self.load()

    def test_inconsistent_account_times_rejected(self):
        self.edit_account(lambda a: a["time"].update(D_hours=999))
        with self.assertRaisesRegex(ValueError, "time constraints"):
            self.load()

    def test_timezone_naive_timestamp_rejected(self):
        self.edit_account(
            lambda a: a["time"].update(presentation_utc="2026-10-23T10:00:00")
        )
        with self.assertRaises(ValueError):
            self.load()

    def test_runtime_configuration_cannot_enable_paid_execution(self):
        self.runtime()
        path = self.exp / "protocol/runtime.json"
        config = loads(path.read_text())
        config["paid_execution_enabled"] = True
        path.write_bytes(json_bytes(config))
        with self.assertRaises(Exception):
            prepare_preview(self.exp, self.qid, "openai-sol")

    def test_model_config_change_requires_new_pin(self):
        self.runtime()
        path = self.exp / "protocol/models.lock.json"
        value = loads(path.read_text())
        value["models"][0]["parameters"]["temperature"] = 0.5
        path.write_bytes(json_bytes(value))
        with self.assertRaisesRegex(ValueError, "Model settings"):
            prepare_preview(self.exp, self.qid, "openai-sol")

    def test_duplicate_keys_and_nonfinite_json_rejected(self):
        for text in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":Infinity}'):
            with self.assertRaises(ValueError):
                loads(text)

    def test_invalid_schedule_settings_rejected(self):
        path = self.exp / "protocol/experiment_config.yaml"
        baseline = load_experiment(path)
        for d in (0, 168, 200, True):
            config = copy.deepcopy(baseline)
            config["schedule"]["response_window_hours"] = d
            path.write_bytes(json_bytes(config))
            with self.assertRaises(ValueError):
                load_experiment(path)
