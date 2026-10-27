"""Per-submission losses using the frozen threshold and scale. Missing is not zero."""

import math
from decimal import Decimal, localcontext

from .accounts import digest, json_bytes
from .configuration import read_json, utc_time
from .resolve import now_utc
from .store import immutable, IntegrityError


def number(value):
    try:
        finite = type(value) in (int, float) and math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("Expected a finite numeric value")
    return Decimal(str(value))


def losses(account, forecast, value):
    """One-observation Brier / SE / normalized SE, not an across-run mean."""
    p, y = number(forecast), number(value)
    result = {
        "outcome": float(y),
        "brier_score": None,
        "squared_error": None,
        "normalized_squared_error": None,
    }
    with localcontext() as ctx:
        ctx.prec = 50
        if account["forecast_format"] == "binary_probability":
            if not 0 <= p <= 1 or account["resolution"]["value_operator"] != ">":
                raise ValueError("Unsupported probability or event operator")
            result["outcome"] = int(y > number(account["resolution"]["threshold"]))
            result["brier_score"] = float((p - Decimal(result["outcome"])) ** 2)
        elif account["forecast_format"] == "point_conditional_mean":
            scale = number(account["normalization"]["scale_s"])
            if scale <= 0:
                raise ValueError("Frozen normalization scale must be positive")
            result["squared_error"] = float((p - y) ** 2)
            result["normalized_squared_error"] = float(((p - y) / scale) ** 2)
        else:
            raise ValueError("Unsupported forecast format")
    if any(v is not None and not math.isfinite(v) for v in result.values()):
        raise ValueError("Non-finite score")
    return result


def score_run(
    store, request, account, outcome, *, scored_at_utc=None, dispatch_tolerance=60
):
    """Call only after ledger reconciliation and archive-backed outcome validation."""
    now = scored_at_utc or now_utc()
    utc_time(now)
    run_id = request["run_id"]
    state = store.summary(run_id)
    result = {
        "score_status": "not_scored",
        "score_reason": state["status"],
        "outcome": None,
        "brier_score": None,
        "squared_error": None,
        "normalized_squared_error": None,
        "scored_at_utc": None,
        "score_scope": None,
        "post_experiment_audit": "pending",
    }
    if state["status"] != "accepted":
        return result
    if outcome is None or outcome["status"] != "resolved":
        result["score_reason"] = "outcome_not_resolved"
        return result
    if (
        request["question_id"] != account["question_id"]
        or outcome["release_target_id"] != account["release_target_id"]
        or outcome["qb_manifest_sha256"] != request["qb_manifest_sha256"]
        or outcome["unit"] != account["unit"]
    ):
        raise IntegrityError("Score target mismatch")
    attempt = state["attempts"][-1]["attempt"]
    receipt_path = store.runpath(run_id, f"attempts/{attempt:04d}/receipt.json")
    receipt = read_json(receipt_path)
    response = receipt["response"]
    publication = (
        outcome["observed_publication_utc"]
        or outcome["publisher_declared_publication_utc"]
    )
    if publication is None:
        result["score_reason"] = "publication_time_unverified"
        return result
    if utc_time(response["received_at_utc"]) >= utc_time(publication):
        result["score_reason"] = "not_before_publication"
        return result
    if utc_time(now) < max(
        utc_time(outcome["resolved_at_utc"]), utc_time(response["received_at_utc"])
    ):
        raise ValueError("Scoring precedes resolution or submission")
    try:
        computed = losses(account, state["value"], outcome["value"])
    except ValueError as error:
        result["score_reason"] = "invalid_score_inputs: " + str(error)
        return result
    if scored_at_utc is None:
        now = now_utc()
    evidence = {
        "run_id": run_id,
        "receipt_sha256": digest(receipt_path.read_bytes()),
        "outcome_sha256": digest(json_bytes(outcome)),
        "qb_manifest_sha256": request["qb_manifest_sha256"],
    }
    path = store.path(f"analysis/score_records/{run_id}.json")
    if path.exists():
        saved = read_json(path)
        if saved["evidence"] != evidence:
            raise IntegrityError("Previously scored evidence changed")
        now = saved["result"]["scored_at_utc"]
    deadline = utc_time(account["time"]["resolution_deadline_utc"])
    delays = []
    if utc_time(now) > deadline:
        delays.append("scored_after_resolution_deadline")
    if utc_time(publication) != utc_time(account["time"]["scheduled_release_utc"]):
        delays.append("publication_schedule_changed")
    if (
        utc_time(response["started_at_utc"])
        - utc_time(account["time"]["presentation_utc"])
    ).total_seconds() > dispatch_tolerance:
        delays.append("late_dispatch")
    result.update(
        computed,
        score_status="scored",
        score_reason=";".join(delays) or None,
        scored_at_utc=now,
        score_scope="supplement" if delays else "primary",
    )
    immutable(
        path,
        json_bytes(
            {
                "schema_version": "0.5.0",
                "mode": state["mode"],
                "evidence": evidence,
                "result": result,
            }
        ),
    )
    return result
