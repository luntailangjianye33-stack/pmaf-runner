"""Export all planned runs, loss records, stage counts and time differences."""

import argparse
import csv
import io
import os
import tempfile
from collections import Counter
from pathlib import Path

from .accounts import inside, json_bytes, prepare_preview
from .configuration import load_experiment, read_json, utc_time
from .resolve import accounts_for_experiment, load_outcome, now_utc
from .score import score_run
from .store import Store, IntegrityError
from .aggregate import summarize


def seconds(later, earlier):
    if later is None or earlier is None:
        return None
    return (utc_time(later) - utc_time(earlier)).total_seconds()


def replace_export(path, raw):
    """Derived exports may be regenerated; evidence and first scores stay immutable."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".export-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(raw)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


def analyze(experiment, *, workers_stopped=False, as_of_utc=None):
    if workers_stopped is not True:
        raise ValueError("Stop workers before reconciliation and export")
    root = Path(experiment).resolve()
    runtime, accounts = accounts_for_experiment(root)
    config = load_experiment(root / "protocol/experiment_config.yaml")
    models = read_json(inside(root, runtime["models_path"]))["models"]
    now = as_of_utc or now_utc()
    utc_time(now)
    outcomes = {a["release_target_id"]: None for a in accounts}
    for target in outcomes:
        outcomes[target] = load_outcome(root, target)
    store = Store(root, simulation=True)
    rows = []
    try:
        reconciliation = store.reconcile(workers_stopped=True)
        if reconciliation["unindexed_files"]:
            raise IntegrityError("Unindexed submission files require inspection")
        registered = {r[0] for r in store.db.execute("SELECT run_id FROM jobs")}
        planned = set()
        for a in accounts:
            o = outcomes[a["release_target_id"]]
            for model in models:
                for rep in range(
                    1, config["question_counts"]["repetitions_per_model_question"] + 1
                ):
                    request = prepare_preview(
                        root, a["question_id"], model["config_id"], rep
                    )
                    rid = request["run_id"]
                    planned.add(rid)
                    exists = rid in registered
                    state = (
                        store.summary(rid)
                        if exists
                        else {"status": "not_registered", "value": None, "attempts": []}
                    )
                    row = {
                        "run_id": rid,
                        "question_id": a["question_id"],
                        "release_target_id": a["release_target_id"],
                        "model_config_id": model["config_id"],
                        "repetition": rep,
                        "is_primary_repetition": rep
                        == config["question_counts"]["primary_repetition"],
                        "mode": "simulation",
                        "format": a["forecast_format"],
                        "dataset": a["dataset"],
                        "geo": a["series_key"]["geo"],
                        "reference_month": a["reference_month"],
                        "analysis_group": a["analysis_group"],
                        "unit": a["unit"],
                        "submission_status": state["status"],
                        "forecast": state["value"],
                        "resolution_status": o["status"] if o else "not_attempted",
                        "resolution_reason": o["reason"] if o else None,
                        "official_value": o["value"] if o else None,
                        "resolution_mode": o["mode"] if o else None,
                        "scale_s": (
                            a["normalization"]["scale_s"]
                            if a["forecast_format"] == "point_conditional_mean"
                            else None
                        ),
                        "threshold": a["resolution"].get("threshold"),
                        "scheduled_presentation_utc": a["time"]["presentation_utc"],
                        "submission_deadline_utc": a["time"]["submission_deadline_utc"],
                        "scheduled_release_utc": a["time"]["scheduled_release_utc"],
                        "resolution_deadline_utc": a["time"]["resolution_deadline_utc"],
                        "started_at_utc": None,
                        "received_at_utc": None,
                        "observed_publication_utc": (
                            o["observed_publication_utc"] if o else None
                        ),
                        "publisher_declared_publication_utc": (
                            o["publisher_declared_publication_utc"] if o else None
                        ),
                        "acquired_at_utc": o["acquired_at_utc"] if o else None,
                        "resolved_at_utc": o["resolved_at_utc"] if o else None,
                    }
                    if state["attempts"]:
                        last = state["attempts"][-1]["attempt"]
                        base = f"attempts/{last:04d}/"
                        row["started_at_utc"] = read_json(
                            store.runpath(rid, base + "start.json")
                        )["started_at_utc"]
                        receipt = store.runpath(rid, base + "receipt.json")
                        if receipt.exists():
                            row["received_at_utc"] = read_json(receipt)["response"][
                                "received_at_utc"
                            ]
                    score = (
                        score_run(
                            store,
                            request,
                            a,
                            o,
                            scored_at_utc=as_of_utc,
                            dispatch_tolerance=config["schedule"][
                                "initial_dispatch_tolerance_seconds"
                            ],
                        )
                        if exists
                        else {
                            "score_status": "not_scored",
                            "score_reason": "not_registered",
                            "outcome": None,
                            "brier_score": None,
                            "squared_error": None,
                            "normalized_squared_error": None,
                            "scored_at_utc": None,
                            "score_scope": None,
                            "post_experiment_audit": "pending",
                        }
                    )
                    row.update(score)
                    for name, later, earlier in (
                        (
                            "dispatch_delay_seconds",
                            "started_at_utc",
                            "scheduled_presentation_utc",
                        ),
                        (
                            "response_duration_seconds",
                            "received_at_utc",
                            "started_at_utc",
                        ),
                        (
                            "receipt_minus_deadline_seconds",
                            "received_at_utc",
                            "submission_deadline_utc",
                        ),
                        (
                            "declared_publication_shift_seconds",
                            "publisher_declared_publication_utc",
                            "scheduled_release_utc",
                        ),
                        (
                            "observed_publication_shift_seconds",
                            "observed_publication_utc",
                            "scheduled_release_utc",
                        ),
                        (
                            "acquisition_after_declared_publication_seconds",
                            "acquired_at_utc",
                            "publisher_declared_publication_utc",
                        ),
                        (
                            "resolution_after_acquisition_seconds",
                            "resolved_at_utc",
                            "acquired_at_utc",
                        ),
                        (
                            "scoring_minus_resolution_deadline_seconds",
                            "scored_at_utc",
                            "resolution_deadline_utc",
                        ),
                    ):
                        row[name] = seconds(row[later], row[earlier])
                    rows.append(row)
        if registered - planned:
            raise IntegrityError("Ledger contains runs outside current experiment plan")
        acquisition = []
        resolution_attempts = Counter()
        for target, outcome in outcomes.items():
            attempts = inside(root, "outcomes/" + target + "/attempts")
            for folder in attempts.glob("*"):
                if folder.is_dir():
                    marker = folder / "resolution.json"
                    resolution_attempts[
                        (
                            read_json(marker)["status"]
                            if marker.exists()
                            else "interrupted"
                        )
                    ] += 1
            if outcome is None:
                acquisition.append("not_completed")
            elif outcome["source_path"] is None:
                acquisition.append("failed")
            else:
                source = inside(root, outcome["source_path"])
                provenance = read_json(
                    source.with_name(source.name + ".provenance.json")
                )
                acquisition.append(
                    "completed" if provenance["status"] == 200 else "http_error"
                )
        summary = {
            "software_version": "0.5.0",
            "mode": "simulation",
            "as_of_utc": now,
            "planned_targets": len(outcomes),
            "planned_accounts": len(accounts),
            "planned_runs": len(rows),
            "registered_runs": len(registered),
            "primary_repetition_runs": sum(r["is_primary_repetition"] for r in rows),
            "submission_counts": dict(Counter(r["submission_status"] for r in rows)),
            "resolution_counts_by_target": dict(
                Counter(
                    o["status"] if o else "not_attempted" for o in outcomes.values()
                )
            ),
            "acquisition_counts_by_target": dict(Counter(acquisition)),
            "resolution_attempt_counts": dict(resolution_attempts),
            "score_counts": dict(
                Counter(
                    r["score_scope"] if r["score_status"] == "scored" else "not_scored"
                    for r in rows
                )
            ),
            "primary_repetition_score_counts": dict(
                Counter(
                    r["score_scope"] if r["score_status"] == "scored" else "not_scored"
                    for r in rows
                    if r["is_primary_repetition"]
                )
            ),
            "unscored_reasons": dict(
                Counter(
                    r["score_reason"] for r in rows if r["score_status"] != "scored"
                )
            ),
            "post_experiment_audit": "pending",
            "operational_success_confirmed": False,
            "publication_time_note": "Publisher datePublished is separate from independently observed availability; absent observations remain null.",
            "reconciliation": reconciliation,
        }
        content = io.StringIO(newline="")
        writer = csv.DictWriter(
            content, fieldnames=list(rows[0]) if rows else ["run_id"]
        )
        writer.writeheader()
        writer.writerows(rows)
        replace_export(
            store.path("analysis/scores.csv"), content.getvalue().encode("utf-8-sig")
        )
        replace_export(store.path("analysis/summary.json"), json_bytes(summary))
        cutoff = min(utc_time(now), utc_time(config["schedule"]["operating_end_utc"]))
        replace_export(store.path("analysis/comparison.json"), json_bytes(
            summarize(rows, deadline_utc=cutoff.isoformat())))
        return summary
    finally:
        store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, type=Path)
    parser.add_argument("--workers-stopped", action="store_true")
    args = parser.parse_args()
    print(
        json_bytes(
            analyze(args.experiment, workers_stopped=args.workers_stopped)
        ).decode("utf8")
    )


if __name__ == "__main__":
    main()
