"""Wall-clock scheduling, CLI stop/restart and immutable bank check; synthetic API only."""

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

from pmaf.accounts import digest, json_bytes
from pmaf.build import manifest
from pmaf.configuration import read_json, utc_time
from pmaf.scheduler import default_settings, stamp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    fixtures = Path(__file__).resolve().parents[1] / "tests/fixtures"
    for source, dest in (("reader_qb", "qb"), ("reader_protocol", "protocol")):
        shutil.copytree(fixtures / source, out / dest)
    t = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(seconds=45)
    c, r, b = (t + timedelta(seconds=n) for n in (90, 100, 130))
    for path in (out / "qb/accounts").glob("*/account.json"):
        account = read_json(path)
        account["bank_id"] = "PMAF_STEP5_WALL_CLOCK_TEST"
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
    config["question_counts"]["repetitions_per_model_question"] = 1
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
    before = manifest(out / "qb")

    def command(name, *extra):
        p = subprocess.run(
            [sys.executable, "-m", "pmaf.cli", name, "--experiment", str(out), *extra],
            capture_output=True,
            text=True,
            encoding="utf8",
            check=True,
        )
        (out / (name + "-result.json")).write_text(p.stdout, encoding="utf8")
        return json.loads(p.stdout)

    command("plan")
    with (out / "daemon.log").open("w", encoding="utf8") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "pmaf.cli", "start", "--experiment", str(out)],
            stdout=log,
            stderr=log,
        )
        try:
            for i in range(80):
                time.sleep(1)
                if process.poll() is not None:
                    raise AssertionError("Scheduler exited before stop")
                # Read receipts; do not launch a status subprocess every second.
                receipts = list((out / "submissions").glob("*/attempts/*/receipt.json"))
                if len(receipts) == 12:
                    break
            else:
                raise AssertionError("12 scheduled responses did not arrive")
            command("stop")
            assert process.wait(timeout=30) == 0
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
    before_attempts = sorted(
        p.relative_to(out).as_posix()
        for p in (out / "submissions").glob("*/attempts/*/start.json")
    )
    command("start", "--once")
    after_attempts = sorted(
        p.relative_to(out).as_posix()
        for p in (out / "submissions").glob("*/attempts/*/start.json")
    )
    assert before_attempts == after_attempts and len(after_attempts) == 12
    status = command("check")
    assert status["events"]["presentation"]["completed"] == 12
    assert before == manifest(out / "qb")
    delays = [
        (utc_time(read_json(p)["response"]["started_at_utc"]) - t).total_seconds()
        for p in receipts
    ]
    assert all(0 <= delay <= 60 for delay in delays)
    report = {
        "status": "PASS",
        "clock": "wall_clock_UTC",
        "transport": "mock",
        "preflight": "synthetic_fixture",
        "responses": 12,
        "paid_calls": 0,
        "duplicate_attempts": 0,
        "qb_unchanged": True,
        "dispatch_delay_seconds": {"min": min(delays), "max": max(delays)},
        "cli_stop_restart": "PASS",
    }
    (out / "step5_summary.json").write_bytes(json_bytes(report))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
