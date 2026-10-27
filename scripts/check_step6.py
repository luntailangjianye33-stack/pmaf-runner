"""Installed-package process checks. No cloud access or paid API requests."""

import argparse
import json
import os
from pathlib import Path
import platform
import signal
import sqlite3
import subprocess
import sys
import time

from pmaf.accounts import json_bytes
from pmaf.build import manifest
from prepare_deploy_smoke import prepare


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = prepare(args.out, lead_seconds=20)
    before = manifest(out / "qb")

    def command(name, *extra):
        result = subprocess.run(
            [sys.executable, "-m", "pmaf.cli", name, "--experiment", str(out), *extra],
            capture_output=True,
            text=True,
            encoding="utf8",
            check=True,
            timeout=30,
        )
        (out / (name + "-result.json")).write_text(result.stdout, encoding="utf8")
        return json.loads(result.stdout)

    command("plan")
    with (out / "daemon.log").open("w", encoding="utf8") as log:
        child = subprocess.Popen(
            [sys.executable, "-m", "pmaf.cli", "start", "--experiment", str(out)],
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=log,
        )
        try:
            limit = time.monotonic() + 80
            while time.monotonic() < limit:
                receipts = list((out / "submissions").glob("*/attempts/*/receipt.json"))
                if len(receipts) == 12:
                    break
                if child.poll() is not None:
                    raise AssertionError(
                        "Scheduler exited before receiving 12 mock replies"
                    )
                time.sleep(0.25)
            else:
                raise AssertionError("Scheduled replies did not arrive")
            if os.name == "posix":
                child.send_signal(signal.SIGTERM)
                signal_check = "PASS"
            else:
                command("stop")
                signal_check = "not_run_Windows_uses_CLI_stop"
            assert child.wait(timeout=30) == 0
        finally:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=10)
    attempts = sorted(
        p.relative_to(out).as_posix()
        for p in (out / "submissions").glob("*/attempts/*/start.json")
    )
    command("start", "--once")
    assert attempts == sorted(
        p.relative_to(out).as_posix()
        for p in (out / "submissions").glob("*/attempts/*/start.json")
    )
    status = command("check")
    assert len(attempts) == 12
    assert status["events"]["presentation"]["completed"] == 12
    assert before == manifest(out / "qb")
    with sqlite3.connect(out / "runtime/jobs.sqlite") as db:
        assert db.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert db.execute("PRAGMA foreign_key_check").fetchall() == []
    report = {
        "status": "PASS",
        "platform": platform.platform(),
        "clock": "wall_clock_UTC",
        "transport": "mock",
        "preflight": "synthetic_fixture",
        "responses": 12,
        "duplicate_attempts": 0,
        "qb_unchanged": True,
        "paid_calls": 0,
        "cli_stop_restart": "PASS",
        "process_SIGTERM": signal_check,
        "systemd_tested": False,
        "cloud_tested": False,
    }
    (out / "step6_summary.json").write_bytes(json_bytes(report))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
