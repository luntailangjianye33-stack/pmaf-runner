import copy
import unittest

from jsonschema import ValidationError
from pmaf.configuration import validate_record


class Records(unittest.TestCase):
    def response(self):
        return {
            "schema_version": "0.2.0",
            "run_id": "a" * 64,
            "attempt": 1,
            "started_at_utc": "2026-10-23T10:00:00Z",
            "received_at_utc": "2026-10-23T10:00:02Z",
            "provider_request_id": None,
            "status": "received",
            "raw_response_path": "submissions/run/raw.json",
            "raw_response_sha256": "b" * 64,
            "error": None,
            "usage": None,
            "cost_jpy": None,
        }

    def outcome(self):
        return {
            "schema_version": "0.2.0",
            "experiment_id": "test",
            "bank_id": "test-bank",
            "qb_manifest_sha256": "a" * 64,
            "release_target_id": "target",
            "reference_month": "2026-09",
            "status": "resolved",
            "value": 1.5,
            "unit": "percent",
            "vintage": "first_release",
            "scheduled_release_utc": "2026-10-30T10:00:00Z",
            "observed_publication_utc": None,
            "acquired_at_utc": "2026-10-30T10:01:00Z",
            "resolved_at_utc": "2026-10-30T10:01:01Z",
            "source_url": "https://example.org/public",
            "source_path": "outcomes/target/release.html",
            "source_sha256": "b" * 64,
            "extraction_location": "table 1; row 2; month 2026-09",
            "reason": None,
        }

    def test_received_response_requires_archived_raw_and_receipt_time(self):
        record = self.response()
        validate_record("response", record)
        for field in ("received_at_utc", "raw_response_path", "raw_response_sha256"):
            bad = copy.deepcopy(record)
            bad[field] = None
            with self.assertRaises(ValidationError):
                validate_record("response", bad)

    def test_uncertain_response_can_keep_null_receipt_and_raw(self):
        record = self.response()
        record.update(
            status="uncertain",
            received_at_utc=None,
            raw_response_path=None,
            raw_response_sha256=None,
            error="connection lost after send",
        )
        validate_record("response", record)

    def test_unknown_fields_and_invalid_dates_rejected(self):
        record = self.response()
        record["password"] = "do-not-save"
        with self.assertRaises(ValidationError):
            validate_record("response", record)
        record = self.response()
        record["received_at_utc"] = "2026-99-99T10:00:00Z"
        with self.assertRaises(ValidationError):
            validate_record("response", record)

    def test_unresolved_is_null_not_zero(self):
        record = self.outcome()
        validate_record("outcome", record)
        record.update(status="unresolved", value=None, reason="source unavailable")
        validate_record("outcome", record)
        record["value"] = 0
        with self.assertRaises(ValidationError):
            validate_record("outcome", record)

    def test_resolved_requires_evidence_and_finite_value(self):
        for field, value in (
            ("source_sha256", None),
            ("extraction_location", None),
            ("value", float("inf")),
        ):
            record = self.outcome()
            record[field] = value
            with self.assertRaises((ValidationError, ValueError)):
                validate_record("outcome", record)
