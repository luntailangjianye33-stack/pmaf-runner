import json, sys, tempfile, unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo
from jsonschema import Draft202012Validator
from pmaf.sources import decimal_value, history_independent
from pmaf.resolve import extract
from pmaf.reproduce import compare


class Guards(unittest.TestCase):
    def test_login_response_not_release(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "login.html"
            p.write_text("<title>EU Login</title>", encoding="utf-8")
            with self.assertRaises(ValueError):
                extract(p, "unemployment", "EA21", "2026-07")

    def test_missing_not_zero(self):
        j = {
            "id": ["geo", "time"],
            "size": [1, 2],
            "dimension": {
                "geo": {"category": {"index": {"EA21": 0}}},
                "time": {"category": {"index": {"2026-01": 0, "2026-02": 1}}},
            },
            "value": {"1": 0},
        }
        self.assertEqual(history_independent(j, {"geo": "EA21"}), {"2026-02": (0, "")})

    def test_bad_numeric_cells_rejected(self):
        for text in [":", "NaN", "inf", "1,2", "<2", ""]:
            with self.assertRaises(ValueError):
                decimal_value(text)

    def test_dst_uses_elapsed_hours(self):
        release = datetime(
            2026, 10, 30, 11, tzinfo=ZoneInfo("Europe/Luxembourg")
        ).astimezone(timezone.utc)
        presentation = release - timedelta(hours=168)
        self.assertEqual(presentation.isoformat(), "2026-10-23T10:00:00+00:00")
        self.assertEqual(
            presentation.astimezone(ZoneInfo("Europe/Luxembourg")).hour, 12
        )

    def test_reproduction_detects_edit_and_extra_file(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / "a"
            b = Path(td) / "b"
            a.mkdir()
            b.mkdir()
            (a / "x").write_text("same")
            (b / "x").write_text("same")
            self.assertEqual(compare(a, b)["status"], "PASS")
            (b / "x").write_text("changed")
            self.assertEqual(compare(a, b)["status"], "FAIL")
            (b / "x").write_text("same")
            (b / "extra").write_text("extra")
            self.assertEqual(compare(a, b)["differences"], ["extra"])

    def test_schema_rejects_runtime_answers(self):
        root = Path(__file__).resolve().parents[1]
        schema = json.loads((root / "schemas/account.schema.json").read_text())
        # An answer cannot be added to an otherwise schema-valid account.
        qb = root / "tests/fixtures/reader_qb"
        account = json.loads(
            next(qb.glob("accounts/*/account.json")).read_text(encoding="utf-8")
        )
        validator = Draft202012Validator(schema)
        self.assertFalse(list(validator.iter_errors(account)))
        account["forecast"] = 0.5
        self.assertTrue(list(validator.iter_errors(account)))


if __name__ == "__main__":
    unittest.main()
