import copy
import csv
import unittest
from datetime import timedelta
from unittest.mock import patch

import test_store as storage_tests
from pmaf.accounts import digest, json_bytes
from pmaf.configuration import read_json, utc_time
from pmaf.resolve import resolve_target, load_outcome, inspect_release, official_url
from pmaf.score import losses, score_run
from pmaf.analyze import analyze
from pmaf.run import run_mock
from pmaf.store import IntegrityError


class Outcomes(unittest.TestCase):
    setUp = storage_tests.SubmissionStore.setUp
    at = storage_tests.SubmissionStore.at

    def account(self, index=0):
        return read_json(self.exp / "qb/accounts" / self.qids[index] / "account.json")

    def fixture(
        self, *, value="14.2", month="Sep 26", modified=None, geo="EA21", unit="bn €"
    ):
        a = self.account()
        pub = a["time"]["scheduled_release_utc"]
        code = "6-13112026-ap"
        url = "https://ec.europa.eu/eurostat/web/products-euro-indicators/w/" + code
        article = {
            "@type": "NewsArticle",
            "mainEntityOfPage": {
                "@id": "https://ec.europa.eu/eurostat/product?code=" + code.upper()
            },
            "datePublished": pub,
            "dateModified": modified or pub,
            "headline": "Trade first estimates",
        }
        html = (
            '<title>Euro indicators - Eurostat</title><script type="application/ld+json">'
            + json_bytes(article).decode()
            + "</script><p>"
            + geo
            + " EU27</p>"
            + f"<table><tr><th>Euro area trade - non seasonally adjusted data ({unit})</th></tr>"
            + f"<tr><td>Flows</td><td>Sep 25</td><td>{month}</td></tr>"
            + f"<tr><td>Extra-EA trade balance</td><td>1.0</td><td>{value}</td></tr></table>"
        )
        path = self.exp / "historical.html"
        path.write_text(html, encoding="utf8")
        prov = self.exp / "historical.provenance.json"
        prov.write_bytes(
            json_bytes(
                {
                    "url": url,
                    "final_url": url,
                    "status": 200,
                    "sha256": digest(path.read_bytes()),
                    "bytes": len(path.read_bytes()),
                    "retrieved_at": "2026-11-13T10:01:00Z",
                }
            )
        )
        return path, prov, url

    def resolve(self, attempt="first", time="2026-11-13T10:02:00Z", **kwargs):
        path, prov, url = self.fixture(**kwargs)
        return resolve_target(
            self.exp,
            self.account()["release_target_id"],
            url,
            attempt_id=attempt,
            archived_source=path,
            archived_provenance=prov,
            clock=lambda: time,
        )

    def test_shared_target_two_formats_and_idempotent_record(self):
        outcome = self.resolve()
        self.assertEqual(outcome["status"], "resolved")
        self.assertEqual(outcome["value"], 14.2)
        self.assertIsNone(outcome["observed_publication_utc"])
        self.assertEqual(self.resolve(time="2026-11-14T10:02:00Z"), outcome)
        self.assertEqual(len(list((self.exp / "outcomes").glob("*/outcome.json"))), 1)
        self.assertEqual(
            self.account()["release_target_id"], self.account(1)["release_target_id"]
        )

    def test_wrong_month_or_unit_or_geography_unresolved(self):
        for n, kw in enumerate(
            (
                {"month": "Oct 26"},
                {"unit": "million EUR"},
                {"geo": "EA20"},
                {"value": ":"},
            )
        ):
            record = self.resolve(attempt=str(n), **kw)
            self.assertEqual(record["status"], "unresolved")
            self.assertIsNone(record["value"])
            self.assertTrue((self.exp / record["source_path"]).exists())
        self.assertFalse(list((self.exp / "outcomes").glob("*/outcome.json")))

    def test_modified_release_not_substituted(self):
        record = self.resolve(modified="2026-11-13T10:01:00Z")
        self.assertIn("modified_release", record["reason"])

    def test_attempt_replay_then_new_attempt_can_resolve(self):
        failed = self.resolve(value=":")
        path, prov, url = self.fixture()
        same = resolve_target(
            self.exp,
            self.account()["release_target_id"],
            url,
            attempt_id="first",
            archived_source=path,
            archived_provenance=prov,
            clock=lambda: "2026-11-13T10:03:00Z",
        )
        self.assertEqual(failed, same)
        self.assertEqual(self.resolve(attempt="second")["status"], "resolved")
        self.assertEqual(
            len(list((self.exp / "outcomes").glob("*/attempts/*/resolution.json"))), 2
        )

    def test_acquisition_before_release_is_blocked(self):
        with self.assertRaisesRegex(ValueError, "before"):
            self.resolve(time=self.t)

    def test_tampered_source_is_rejected_on_read(self):
        outcome = self.resolve()
        (self.exp / outcome["source_path"]).write_bytes(b"changed")
        with self.assertRaises(IntegrityError):
            load_outcome(self.exp, outcome["release_target_id"])

    def test_url_must_be_exact_official_release(self):
        for url in (
            "https://evil.example/release",
            "https://ec.europa.eu.evil.example/eurostat/web/products-euro-indicators/w/6-13112026-ap",
            "https://ec.europa.eu/eurostat/web/products-euro-indicators/w/6-13112026-ap?x=1",
        ):
            with self.assertRaises(ValueError):
                official_url(url)

    def test_historical_provenance_mismatch_stops(self):
        path, prov, url = self.fixture()
        path.write_bytes(b"changed")
        with self.assertRaises(IntegrityError):
            resolve_target(
                self.exp,
                self.account()["release_target_id"],
                url,
                attempt_id="first",
                archived_source=path,
                archived_provenance=prov,
                clock=lambda: "2026-11-13T10:02:00Z",
            )

    def test_live_fetch_is_connected_and_failure_retained(self):
        path, prov, url = self.fixture()
        raw = path.read_bytes()
        meta = read_json(prov)

        def fake_fetch(root, spec):
            (root / spec["path"]).write_bytes(raw)
            (root / (spec["path"] + ".provenance.json")).write_bytes(json_bytes(meta))

        with patch("pmaf.resolve.fetch", side_effect=fake_fetch) as call:
            result = resolve_target(
                self.exp,
                self.account()["release_target_id"],
                url,
                attempt_id="live-boundary",
                clock=lambda: "2026-11-13T10:02:00Z",
            )
        call.assert_called_once()
        self.assertEqual(result["mode"], "official_acquisition")
        self.assertEqual(result["status"], "resolved")

    def test_acquisition_failure_null_and_reported(self):
        _, _, url = self.fixture()
        with patch("pmaf.resolve.fetch", return_value={"status": "ERROR"}):
            result = resolve_target(
                self.exp,
                self.account()["release_target_id"],
                url,
                attempt_id="network-failure",
                clock=lambda: "2026-11-13T10:02:00Z",
            )
        self.assertEqual(result["status"], "unresolved")
        self.assertIsNone(result["value"])
        self.assertIsNone(result["source_path"])

    def test_hand_calculation_equality_is_no_and_scale_squared(self):
        binary = copy.deepcopy(self.account())
        binary["resolution"]["threshold"] = 2
        self.assertEqual(losses(binary, 0.25, 2)["brier_score"], 0.0625)
        self.assertEqual(losses(binary, 0.25, 3)["brier_score"], 0.5625)
        point = copy.deepcopy(self.account(1))
        point["normalization"]["scale_s"] = 2
        self.assertEqual(losses(point, 5, 3)["squared_error"], 4)
        self.assertEqual(losses(point, 5, 3)["normalized_squared_error"], 1)
        for bad in (0, -1, float("nan")):
            point["normalization"]["scale_s"] = bad
            with self.assertRaises(ValueError):
                losses(point, 5, 3)

    def test_missing_unresolved_invalid_are_not_zero_scores(self):
        for qid in self.qids:
            run_mock(self.exp, qid, "openai-sol", scenario="invalid")
        self.resolve()
        summary = analyze(
            self.exp, workers_stopped=True, as_of_utc="2026-11-13T10:03:00Z"
        )
        self.assertEqual(summary["planned_runs"], 36)
        self.assertEqual(summary["score_counts"], {"not_scored": 36})
        with (self.exp / "analysis/scores.csv").open(encoding="utf-8-sig") as stream:
            rows = list(csv.DictReader(stream))
        self.assertTrue(
            all(r["brier_score"] == "" and r["squared_error"] == "" for r in rows)
        )

    def test_first_score_time_is_preserved_and_late_score_supplement(self):
        for qid in self.qids:
            run_mock(self.exp, qid, "openai-sol")
        self.resolve()
        first = analyze(
            self.exp, workers_stopped=True, as_of_utc="2026-11-13T10:03:00Z"
        )
        self.assertEqual(first["score_counts"], {"primary": 2, "not_scored": 34})
        later = analyze(
            self.exp, workers_stopped=True, as_of_utc="2026-11-16T10:00:00Z"
        )
        self.assertEqual(later["score_counts"], first["score_counts"])
        run_mock(self.exp, self.qids[0], "openai-sol", 2)
        later = analyze(
            self.exp, workers_stopped=True, as_of_utc="2026-11-16T10:00:00Z"
        )
        self.assertEqual(later["score_counts"]["supplement"], 1)

    def test_unresolved_then_resolved_is_not_permanently_zero(self):
        run_mock(self.exp, self.qids[0], "openai-sol")
        self.resolve(value=":")
        a = analyze(self.exp, workers_stopped=True, as_of_utc="2026-11-13T10:03:00Z")
        self.assertEqual(a["score_counts"]["not_scored"], 36)
        self.resolve(attempt="second")
        b = analyze(self.exp, workers_stopped=True, as_of_utc="2026-11-13T10:04:00Z")
        self.assertEqual(b["score_counts"]["primary"], 1)

    def test_received_at_publication_not_scored(self):
        run_mock(self.exp, self.qids[0], "openai-sol")
        o = self.resolve()
        o["observed_publication_utc"] = self.at(seconds=1)
        result = score_run(
            self.store,
            self.request,
            self.account(),
            o,
            scored_at_utc="2026-11-13T10:03:00Z",
        )
        self.assertEqual(result["score_reason"], "not_before_publication")
        self.assertIsNone(result["brier_score"])

    def test_worker_stop_required(self):
        with self.assertRaises(ValueError):
            analyze(self.exp)

    def test_null_article_timestamp_is_rejected(self):
        path, _, url = self.fixture()
        text = path.read_text(encoding="utf8").replace(
            '"datePublished": "2026-11-13T10:00:00Z"', '"datePublished": null'
        )
        path.write_text(text, encoding="utf8")
        with self.assertRaisesRegex(ValueError, "metadata_types"):
            inspect_release(path, self.account(), url)

    def test_previous_month_inside_a_later_table_is_rejected(self):
        path, _, url = self.fixture()
        text = path.read_text(encoding="utf8").replace(
            "<td>Sep 26</td>", "<td>Sep 26</td><td>Oct 26</td>"
        )
        text = text.replace("<td>14.2</td>", "<td>14.2</td><td>12.0</td>")
        path.write_text(text, encoding="utf8")
        with self.assertRaisesRegex(ValueError, "latest_month"):
            inspect_release(path, self.account(), url)


if __name__ == "__main__":
    unittest.main()
