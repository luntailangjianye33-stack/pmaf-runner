"""Offline construction checks; readiness is reported separately from file integrity."""

import argparse, csv, json, math
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
from jsonschema import Draft202012Validator
from .sources import read, history_independent
from .configuration import load_experiment
from .resolve import extract
from .build import sha, dump, manifest


def validate(exp, qb, code):
    checks = []

    def check(name, ok, detail=""):
        checks.append(
            {"check": name, "status": "PASS" if ok else "FAIL", "detail": detail}
        )

    cfg = load_experiment(exp / "protocol/experiment_config.yaml")
    reg = {
        (r["registry_id"], r["dataset"]): r
        for r in read(exp / "protocol/series_registry.json")
    }
    settings = read(exp / "protocol/build_settings.json")
    schema = Draft202012Validator(read(qb / "global/account.schema.json"))
    accounts = [read(p) for p in sorted((qb / "accounts").glob("*/account.json"))]
    check("nonempty_bank", bool(accounts))
    check(
        "manifest_exact_inventory", read(qb / "manifest.json")["files"] == manifest(qb)
    )
    for inv, base in [("input_inventory.json", exp), ("code_inventory.json", code)]:
        for r in read(qb / "management" / inv)["files"]:
            p = base / r["path"]
            check("inventory:" + r["path"], p.is_file() and sha(p) == r["sha256"])
    failures = []
    for p in (exp / "inputs").rglob("*.provenance.json"):
        v = read(p)
        raw = p.with_name(p.name.removesuffix(".provenance.json"))
        check(
            "raw_archive:" + str(raw.relative_to(exp)),
            raw.is_file()
            and raw.stat().st_size == v["bytes"]
            and sha(raw) == v["sha256"],
        )
        if v["status"] != 200:
            failures.append(
                {"path": str(raw.relative_to(exp)), "http_status": v["status"]}
            )
    identities = set()
    pairs = {}
    for a in accounts:
        ident = a["question_id"]
        prefix = ident + ":"
        r = reg[(a["registry_id"], a["dataset"])]
        root = qb / "accounts" / ident
        check(
            prefix + "schema",
            not list(schema.iter_errors(a)),
            str([e.message for e in schema.iter_errors(a)]),
        )
        key = (
            a["dataset"],
            tuple(sorted(a["series_key"].items())),
            a["reference_month"],
            a["resolution"]["vintage"],
            a["forecast_format"],
        )
        check(prefix + "unique_series_month_vintage_format", key not in identities)
        identities.add(key)
        check(
            prefix + "registry_dimensions",
            a["dataset"] == r["dataset"]
            and a["series_key"] == dict(r["filters"], geo=a["series_key"]["geo"])
            and a["series_key"]["geo"] in r["regions"],
        )
        raw = exp / a["input_provenance"]["history_file"]
        j = read(raw)
        data = history_independent(j, a["series_key"])
        check(
            prefix + "raw_history_sha",
            sha(raw) == a["input_provenance"]["history_sha256"],
        )
        with (root / "data/history.csv").open(encoding="utf-8", newline="") as f:
            hist = list(csv.DictReader(f))
        periods = sorted(data)[-24:]
        check(
            prefix + "history_length_and_latest",
            len(hist) == 24 and [h["period"] for h in hist] == periods,
        )
        nums = [int(t[:4]) * 12 + int(t[5:]) for t in periods]
        check(
            prefix + "history_consecutive",
            all(y - x == 1 for x, y in zip(nums, nums[1:])),
        )
        check(
            prefix + "history_independent_decode",
            all(
                Decimal(h["value"])
                == Decimal(str(data[h["period"]][0]))
                * Decimal(str(r["input_multiplier"]))
                and h["status_flag"] == data[h["period"]][1]
                for h in hist
            ),
        )
        check(
            prefix + "no_target_leak_in_snapshot",
            all(t < a["reference_month"] for t in data),
        )
        values = [float(h["value"]) for h in hist]
        mean = math.fsum(values) / len(values)
        sd = math.sqrt(math.fsum((v - mean) ** 2 for v in values) / (len(values) - 1))
        check(
            prefix + "finite_positive_scale",
            all(math.isfinite(v) for v in values)
            and sd > 0
            and math.isclose(sd, a["normalization"]["scale_s"], rel_tol=1e-12),
        )
        check(
            prefix + "anchor_exact",
            a["historical_reference"]["period"] == hist[-1]["period"]
            and Decimal(str(a["historical_reference"]["value"]))
            == Decimal(hist[-1]["value"]),
        )
        t = a["time"]
        T, C, R, B = [
            datetime.fromisoformat(t[k])
            for k in [
                "presentation_utc",
                "submission_deadline_utc",
                "scheduled_release_utc",
                "resolution_deadline_utc",
            ]
        ]
        check(
            prefix + "time_equations",
            R - T == timedelta(hours=cfg["schedule"]["forecast_lead_hours"])
            and C - T == timedelta(hours=cfg["schedule"]["response_window_hours"])
            and B - R
            == timedelta(hours=cfg["schedule"]["primary_scoring_allowance_hours"]),
        )
        check(
            prefix + "time_order_bounds",
            datetime.fromisoformat(cfg["schedule"]["operating_start_utc"])
            <= T
            < C
            < R
            < B
            <= datetime.fromisoformat(cfg["schedule"]["operating_end_utc"]),
        )
        local = R.astimezone(ZoneInfo(settings["release_timezone"]))
        check(
            prefix + "local_release_policy",
            local.isoformat() == t["scheduled_release_local"]
            and local.strftime("%H:%M:%S") == settings["release_local_time"],
        )
        check(
            prefix + "release_window",
            cfg["collection"]["release_date_start_inclusive"]
            <= local.date().isoformat()
            <= cfg["collection"]["release_date_end_inclusive"],
        )
        check(
            prefix + "snapshot_before_presentation",
            datetime.fromisoformat(a["input_provenance"]["retrieved_at"]) < T,
        )
        for rel in a["materials"] + [
            a["local_rules"],
            a["global_rules"],
            "question.md",
        ]:
            check(prefix + "reference:" + rel, (root / rel).is_file())
        check(
            prefix + "unit_consistency",
            a["unit"]
            == r["unit"]
            == a["resolution"]["unit"]
            == a["normalization"]["unit"],
        )
        if a["forecast_format"] == "binary_probability":
            check(
                prefix + "binary_contract",
                a["response_contract"]["minimum"] == 0
                and a["response_contract"]["maximum"] == 1
                and a["resolution"]["value_operator"] == ">"
                and a["resolution"]["equal_means"] == "NO"
                and a["resolution"]["threshold"] == a["historical_reference"]["value"],
            )
        else:
            check(
                prefix + "point_contract",
                a["response_contract"]["target_functional"] == "conditional_mean"
                and a["response_contract"]["minimum"] == r["minimum"]
                and a["response_contract"]["maximum"] == r["maximum"],
            )
        for f in a["resolution"]["historical_fixture_evidence"]:
            found = extract(
                exp / f["file"],
                r["resolution_kind"],
                a["series_key"]["geo"],
                f["reference_month"],
            )
            check(
                prefix + "fixture:" + f["release_date"],
                found == f["extracted"] and found["value"] == f["expected"],
            )
        decisions = [
            e
            for e in read(qb / "management/eligibility.json")
            if e["question_id"] == ident
        ]
        expected = (
            "FAIL"
            if any(d["decision"] == "FAIL" for d in decisions)
            else (
                "UNVERIFIED"
                if any(d["decision"] == "UNVERIFIED" for d in decisions)
                else "PASS"
            )
        )
        check(
            prefix + "eligibility_record",
            len(decisions) == 12
            and len({d["criterion_id"] for d in decisions}) == 12
            and expected == a["eligibility_status"],
        )
        fixture_ok = (
            len(
                {
                    f["release_date"]
                    for f in a["resolution"]["historical_fixture_evidence"]
                }
            )
            >= settings["minimum_past_release_fixtures"]
        )
        check(
            prefix + "no_unverified_fixture_promoted",
            fixture_ok or a["eligibility_status"] != "PASS",
        )
        check(
            prefix + "prototype_execution_disabled",
            a["execution_gate"]["enabled"] is False
            and a["phase"] == "prototype_not_frozen",
        )
        pairs.setdefault(a["release_target_id"], []).append(a)
    for target, aa in pairs.items():
        check(
            target + ":two_formats",
            len(aa) == 2
            and {a["forecast_format"] for a in aa}
            == {"binary_probability", "point_conditional_mean"},
        )
        check(
            target + ":paired_inputs",
            all(
                aa[0][k] == aa[1][k]
                for k in [
                    "series_key",
                    "time",
                    "input_provenance",
                    "normalization",
                    "historical_reference",
                ]
            )
            and sha(qb / "accounts" / aa[0]["question_id"] / "data/history.csv")
            == sha(qb / "accounts" / aa[1]["question_id"] / "data/history.csv"),
        )
    select = read(qb / "management/selection.json")
    check("selection_no_execution", select["selected_for_execution"] == [])
    check(
        "selection_eligible_exact",
        set(select["eligible_ids"])
        == {a["question_id"] for a in accounts if a["eligibility_status"] == "PASS"},
    )
    with (qb / "index.csv").open(encoding="utf-8", newline="") as f:
        index = list(csv.DictReader(f))
    check(
        "index_exact_ids",
        len(index) == len(accounts)
        and {r["question_id"] for r in index} == {a["question_id"] for a in accounts},
    )
    held = [
        {"question_id": a["question_id"], "status": a["eligibility_status"]}
        for a in accounts
        if a["eligibility_status"] != "PASS"
    ]
    return {
        "construction_integrity": (
            "PASS" if all(c["status"] == "PASS" for c in checks) else "FAIL"
        ),
        "execution_readiness": "HOLD",
        "formal_freeze": False,
        "checks_passed": sum(c["status"] == "PASS" for c in checks),
        "checks_failed": sum(c["status"] == "FAIL" for c in checks),
        "accounts": len(accounts),
        "targets": len(pairs),
        "held_accounts": held,
        "failed_fetch_attempts_retained": failures,
        "checks": checks,
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--experiment", type=Path, required=True)
    ap.add_argument("--qb", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    report = validate(a.experiment, a.qb, Path(__file__).resolve().parents[2])
    dump(a.out, report)
    print(
        json.dumps(
            {
                k: v
                for k, v in report.items()
                if k
                not in ["checks", "held_accounts", "failed_fetch_attempts_retained"]
            },
            indent=2,
        )
    )
    for c in report["checks"]:
        if c["status"] == "FAIL":
            print(c)
    raise SystemExit(1 if report["checks_failed"] else 0)
