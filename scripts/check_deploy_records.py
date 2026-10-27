"""Compare stopped deployment-smoke records across service or VM restarts.

Run after systemctl stop. This checks saved data, not service availability.
"""

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import platform

from pmaf.accounts import digest, json_bytes
from pmaf.configuration import read_json
from pmaf.scheduler import RunnerLock, Scheduler
from pmaf.store import immutable


def snapshot(experiment):
    root = Path(experiment).resolve()
    with RunnerLock(root):
        scheduler = Scheduler(root)
        try:
            accounts = list((root / "qb/accounts").glob("*/account.json"))
            if len(accounts) != 2 or any(
                read_json(p)["bank_id"] != "PMAF_STEP6_DEPLOY_SMOKE"
                for p in accounts
            ):
                raise ValueError("Expected the dedicated 2-question deployment smoke bank")
            recovery = scheduler.recover()
            db = scheduler.db
            if [r[0] for r in db.execute("PRAGMA integrity_check")] != ["ok"]:
                raise ValueError("SQLite integrity check failed")
            if db.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("SQLite foreign key check failed")
            attempts = [
                dict(r) for r in db.execute(
                    "SELECT * FROM attempts ORDER BY run_id, attempt"
                )
            ]
            jobs = [dict(r) for r in db.execute("SELECT * FROM jobs ORDER BY run_id")]
            status = scheduler.status()
            if (
                len(jobs) != 12
                or len(attempts) != 12
                or any(
                    r["attempt"] != 1 or r["acceptance"] != "accepted"
                    for r in attempts
                )
                or status["events"].get("presentation") != {"completed": 12}
            ):
                raise ValueError("Expected exactly 12 accepted first attempts and completed presentations")
            files = {
                p.relative_to(root).as_posix(): digest(p.read_bytes())
                for folder in ("qb", "protocol", "submissions")
                for p in sorted((root / folder).rglob("*"))
                if p.is_file()
            }
        finally:
            scheduler.close()
    boot = Path("/proc/sys/kernel/random/boot_id")
    return {
        "schema_version": "0.1.0",
        "scope": "stopped_deployment_smoke_records",
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "boot_id": boot.read_text().strip() if platform.system() == "Linux" else None,
        "experiment": str(root),
        "jobs": jobs,
        "attempts": attempts,
        "files": files,
        "reconciliation": recovery,
    }


def compare(current, baseline, require_new_boot=False):
    for key in ("schema_version", "scope", "experiment", "jobs", "attempts", "files"):
        if key not in baseline or current[key] != baseline[key]:
            raise ValueError(f"Deployment records differ: {key}")
    if require_new_boot and (
        not current["boot_id"]
        or not baseline.get("boot_id")
        or current["boot_id"] == baseline["boot_id"]
    ):
        raise ValueError("A different Linux boot ID is required")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--require-new-boot", action="store_true")
    args = parser.parse_args(argv)
    if args.require_new_boot and not args.baseline:
        parser.error("--require-new-boot requires --baseline")
    output = args.out.resolve()
    root = args.experiment.resolve()
    if output.is_relative_to(root):
        parser.error("Save evidence outside the experiment directory")
    if output.exists():
        parser.error("Evidence already exists; choose a new output file")
    record = snapshot(root)
    if args.baseline:
        compare(record, read_json(args.baseline), args.require_new_boot)
    record["comparison"] = "unchanged" if args.baseline else "baseline"
    record["new_boot_verified"] = args.require_new_boot
    immutable(output, json_bytes(record))
    print(json.dumps({
        "status": "PASS",
        "comparison": record["comparison"],
        "new_boot_verified": args.require_new_boot,
        "scope": record["scope"],
    }))


if __name__ == "__main__":
    main()
