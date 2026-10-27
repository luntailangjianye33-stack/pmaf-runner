"""Replay two past official releases per target, with synthetic forecasts only."""

import argparse
import copy
import csv
from datetime import timedelta
from decimal import Decimal
import math
from pathlib import Path
import shutil
from unittest.mock import patch
from zoneinfo import ZoneInfo

from pmaf import __version__
from pmaf.accounts import digest, json_bytes
from pmaf.analyze import analyze
from pmaf.build import manifest, iso
from pmaf.configuration import read_json, utc_time
from pmaf.providers.mock import MockTransport, SimulationClock
from pmaf.resolve import (
    inspect_release,
    resolve_target,
    load_outcome,
    accounts_for_experiment,
)
from pmaf.run import run_mock
from pmaf.score import score_run
from pmaf.store import Store


def make_replay(source, out, n):
    """Create a TEST-ONLY bank. Retained history is not a historical information set."""
    out.mkdir(parents=True, exist_ok=False)
    shutil.copytree(source / "protocol", out / "protocol")
    shutil.copytree(source / "qb/global", out / "qb/global")
    reviews = read_json(source / "protocol/fixture_review.json")["results"]
    mappings = {}
    for path in sorted((source / "qb/accounts").glob("*/account.json")):
        a = read_json(path)
        matches = sorted(
            [
                r
                for r in reviews
                if r["dataset"] == a["dataset"] and r["geo"] == a["series_key"]["geo"]
            ],
            key=lambda r: r["release_date"],
        )
        assert len(matches) == 2
        fixture = matches[n]
        test = copy.deepcopy(a)
        test["reference_month"] = fixture["reference_month"]
        extracted = inspect_release(source / fixture["file"], test, fixture["url"])
        assert Decimal(str(extracted["value"])) == Decimal(str(fixture["expected"]))
        pub = utc_time(extracted["publisher_declared_publication_utc"])
        oldmonth = a["reference_month"]
        for key in ("question_id", "release_target_id", "question_en", "question_ja"):
            test[key] = test[key].replace(oldmonth, test["reference_month"])
        test["bank_id"] = f"PMAF_STEP4_HISTORICAL_TEST_{n+1}"
        test["execution_gate"][
            "reason"
        ] = "TEST ONLY: historical source replay and synthetic forecasts; materials are not a historical information set"
        t = test["time"]
        t.update(
            scheduled_release_utc=iso(pub),
            scheduled_release_local=pub.astimezone(
                ZoneInfo("Europe/Luxembourg")
            ).isoformat(),
            presentation_utc=iso(pub - timedelta(hours=t["H_hours"])),
            submission_deadline_utc=iso(
                pub - timedelta(hours=t["H_hours"] - t["D_hours"])
            ),
            resolution_deadline_utc=iso(pub + timedelta(hours=t["b_hours"])),
        )
        dest = out / "qb/accounts" / test["question_id"]
        shutil.copytree(path.parent, dest)
        (dest / "account.json").write_bytes(json_bytes(test))
        for name in ("question.md", "materials.md", "local_rules.md"):
            p = dest / name
            p.write_text(
                "TEST FIXTURE ONLY — not a historical forecasting experiment.\n\n"
                + p.read_text(encoding="utf8").replace(
                    oldmonth, test["reference_month"]
                ),
                encoding="utf8",
            )
        mappings[test["release_target_id"]] = fixture
    (out / "qb/manifest.json").write_bytes(
        json_bytes({"bank_id": test["bank_id"], "files": manifest(out / "qb")})
    )
    config = read_json(out / "protocol/experiment_config.yaml")
    config["experiment_id"] = out.name
    config["schedule"]["operating_start_utc"] = "2026-07-01T00:00:00Z"
    config["schedule"]["operating_end_utc"] = "2026-12-01T00:00:00Z"
    (out / "protocol/experiment_config.yaml").write_bytes(json_bytes(config))
    runtime = read_json(out / "protocol/runtime.json")
    runtime.update(
        experiment_id=out.name,
        qb_manifest_sha256=digest((out / "qb/manifest.json").read_bytes()),
    )
    (out / "protocol/runtime.json").write_bytes(json_bytes(runtime))
    (out / "README.md").write_text(
        "# 過去資料による機能検査\n\n公式原本と模擬回答を使う。時刻は模擬時計。履歴・尺度は試作QBのものを検査に再利用しており、過去時点の予測実験ではない。実験用QBやモデルの成績として使用しない。\n",
        encoding="utf8",
    )
    return mappings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    source, out = args.source.resolve(), args.out.resolve()
    original = manifest(source / "qb")
    original_manifest = (source / "qb/manifest.json").read_bytes()
    out.mkdir(parents=True, exist_ok=False)
    rounds = []
    with patch(
        "socket.socket",
        side_effect=AssertionError("Offline replay: network prohibited"),
    ):
        for n in range(2):
            exp = out / f"historical_replay_{n+1}"
            mapping = make_replay(source, exp, n)
            runtime, accounts = accounts_for_experiment(exp)
            qb_before = manifest(exp / "qb")
            models = read_json(exp / "protocol/models.lock.json")["models"]
            for a in accounts:
                value = (
                    0.25
                    if a["forecast_format"] == "binary_probability"
                    else mapping[a["release_target_id"]]["expected"]
                    + 2 * a["normalization"]["scale_s"]
                )
                for m in models:
                    clock = SimulationClock(a["time"]["presentation_utc"])
                    transport = MockTransport(
                        clock, answer=json_bytes({"value": value}).decode()
                    )
                    assert (
                        run_mock(
                            exp,
                            a["question_id"],
                            m["config_id"],
                            clock=clock,
                            transport=transport,
                        )["status"]
                        == "accepted"
                    )
            for target, fixture in mapping.items():
                a = next(a for a in accounts if a["release_target_id"] == target)
                now = iso(
                    utc_time(a["time"]["scheduled_release_utc"]) + timedelta(minutes=2)
                )
                raw = source / fixture["file"]
                result = resolve_target(
                    exp,
                    target,
                    fixture["url"],
                    attempt_id="archived",
                    archived_source=raw,
                    archived_provenance=raw.with_name(raw.name + ".provenance.json"),
                    clock=lambda: now,
                )
                assert result["status"] == "resolved", result
                assert result["value"] == fixture["expected"]
            store = Store(exp, simulation=True)
            try:
                store.reconcile(workers_stopped=True)
                verified_outcomes = {
                    target: load_outcome(exp, target) for target in mapping
                }
                for (rid,) in store.db.execute("SELECT run_id FROM jobs").fetchall():
                    request = store.request(rid)
                    a = next(
                        a
                        for a in accounts
                        if a["question_id"] == request["question_id"]
                    )
                    outcome = verified_outcomes[a["release_target_id"]]
                    now = iso(
                        utc_time(a["time"]["scheduled_release_utc"])
                        + timedelta(minutes=3)
                    )
                    result = score_run(store, request, a, outcome, scored_at_utc=now)
                    assert result["score_scope"] == "primary"
                    forecast = store.summary(rid)["value"]
                    y = Decimal(str(mapping[a["release_target_id"]]["expected"]))
                    if a["forecast_format"] == "binary_probability":
                        expected = (
                            Decimal(str(forecast))
                            - int(y > Decimal(str(a["resolution"]["threshold"])))
                        ) ** 2
                        assert math.isclose(
                            result["brier_score"], float(expected), abs_tol=1e-12
                        )
                    else:
                        se = (Decimal(str(forecast)) - y) ** 2
                        expected = se / Decimal(str(a["normalization"]["scale_s"])) ** 2
                        assert math.isclose(
                            result["squared_error"], float(se), rel_tol=1e-12
                        )
                        assert math.isclose(
                            result["normalized_squared_error"],
                            float(expected),
                            rel_tol=1e-12,
                        )
                        assert math.isclose(
                            result["normalized_squared_error"], 4, rel_tol=1e-12
                        )
            finally:
                store.close()
            summary = analyze(
                exp, workers_stopped=True, as_of_utc="2026-10-07T12:00:00Z"
            )
            assert summary["planned_runs"] == 540 and summary["registered_runs"] == 180
            assert summary["score_counts"] == {"primary": 180, "not_scored": 360}
            assert summary["resolution_counts_by_target"] == {"resolved": 15}
            assert len(list((exp / "outcomes").glob("*/outcome.json"))) == 15
            assert qb_before == manifest(exp / "qb")
            rounds.append(summary)
            print(
                f"Historical replay {n+1}: 15 targets, 180 synthetic forecasts scored.",
                flush=True,
            )
    assert (
        original == manifest(source / "qb")
        and original_manifest == (source / "qb/manifest.json").read_bytes()
    )
    summary = {
        "status": "PASS",
        "software_version": __version__,
        "historical_target_release_checks": 30,
        "synthetic_forecasts_scored": 360,
        "live_forecasts": 0,
        "model_api_calls": 0,
        "original_qb_unchanged": True,
        "test_banks_unchanged_during_execution": True,
        "independent_decimal_score_recalculation": "PASS",
        "rounds": rounds,
    }
    (out / "step4_summary.json").write_bytes(json_bytes(summary))
    print(json_bytes(summary).decode("utf8"))


if __name__ == "__main__":
    main()
