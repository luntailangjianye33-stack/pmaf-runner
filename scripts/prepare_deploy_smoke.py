"""Create a fresh synthetic bank for cloud deployment checks; no API calls."""

import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path
import shutil
from zoneinfo import ZoneInfo

from pmaf.accounts import digest, json_bytes
from pmaf.build import manifest
from pmaf.configuration import read_json
from pmaf.scheduler import default_settings, stamp


def prepare(out, lead_seconds=600):
    if type(lead_seconds) is not int or not 10 <= lead_seconds <= 86400:
        raise ValueError("Lead must be between 10 and 86400 seconds")
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    fixtures = Path(__file__).resolve().parents[1] / "tests/fixtures"
    for source, dest in (("reader_qb", "qb"), ("reader_protocol", "protocol")):
        shutil.copytree(fixtures / source, out / dest)
    t = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(
        seconds=lead_seconds
    )
    c, r, b = (t + timedelta(seconds=n) for n in (90, 100, 130))
    for path in (out / "qb/accounts").glob("*/account.json"):
        account = read_json(path)
        account["bank_id"] = "PMAF_STEP6_DEPLOY_SMOKE"
        account["execution_gate"][
            "reason"
        ] = "Synthetic scheduler test only; historical materials are not contemporary forecasts"
        account["time"].update(
            presentation_utc=stamp(t),
            submission_deadline_utc=stamp(c),
            scheduled_release_utc=stamp(r),
            resolution_deadline_utc=stamp(b),
            scheduled_release_local=r.astimezone(
                ZoneInfo("Europe/Luxembourg")
            ).isoformat(),
            H_hours=100 / 3600,
            D_hours=90 / 3600,
            b_hours=30 / 3600,
        )
        path.write_bytes(json_bytes(account))
    (out / "qb/manifest.json").write_bytes(
        json_bytes({"bank_id": account["bank_id"], "files": manifest(out / "qb")})
    )
    config = read_json(out / "protocol/experiment_config.yaml")
    config["experiment_id"] = out.name
    config["question_counts"].update(
        count_status="synthetic_deployment_test",
        expected_europe_releases=1,
        expected_europe_targets=1,
        expected_primary_requests=12,
        expected_total_questions=2,
        expected_total_requests=12,
        expected_total_targets=1,
        final_target_count=1,
        repetitions_per_model_question=1,
    )
    config["schedule"].update(
        forecast_lead_hours=100 / 3600,
        response_window_hours=90 / 3600,
        primary_scoring_allowance_hours=30 / 3600,
        operating_start_utc=stamp(t - timedelta(days=1)),
        operating_end_utc=stamp(b + timedelta(days=8)),
    )
    (out / "protocol/experiment_config.yaml").write_bytes(json_bytes(config))
    runtime = {
        "schema_version": "0.2.0",
        "experiment_id": out.name,
        "mode": "preview",
        "paid_execution_enabled": False,
        "qb_path": "qb",
        "qb_manifest_sha256": digest((out / "qb/manifest.json").read_bytes()),
        "models_path": "protocol/models.lock.json",
        "models_sha256": digest((out / "protocol/models.lock.json").read_bytes()),
        "clock_mode": "account_schedule",
    }
    (out / "protocol/runtime.json").write_bytes(json_bytes(runtime))
    fixture = out / "protocol/preflight-fixture.json"
    fixture.write_bytes(
        json_bytes(
            {"mode": "simulation", "calendar": "unchanged", "publication": "not_found"}
        )
    )
    settings = default_settings(out)
    settings.update(
        mock_delay_seconds=0,
        preflight={
            "kind": "fixture",
            "path": "protocol/preflight-fixture.json",
            "sha256": digest(fixture.read_bytes()),
        },
    )
    (out / "protocol/scheduler.json").write_bytes(json_bytes(settings))
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--lead-seconds", type=int, default=600)
    args = parser.parse_args()
    out = prepare(args.out, args.lead_seconds)
    print("Created simulation-only bank:", out)
    print("Presentation is scheduled in", args.lead_seconds, "seconds")
    print("2 questions x 6 mock models x 1 repetition; no real forecasts")


if __name__ == "__main__":
    main()
