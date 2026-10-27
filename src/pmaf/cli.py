"""Local, persistent prototype scheduler. No command enables paid model calls."""

import argparse
import json
from pathlib import Path
import signal
import threading
from contextlib import contextmanager

from .accounts import json_bytes
from .analyze import analyze
from .scheduler import Scheduler, RunnerLock, default_settings
from .store import immutable


@contextmanager
def termination_event():
    """Defer SIGTERM handling until outside SQLite transactions."""
    event = threading.Event()
    previous = None
    installed = threading.current_thread() is threading.main_thread()
    if installed:
        previous = signal.signal(signal.SIGTERM, lambda *_: event.set())
    try:
        yield event
    finally:
        if installed:
            signal.signal(signal.SIGTERM, previous)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "command",
        choices=("init", "plan", "start", "stop", "status", "check", "analyze"),
    )
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--once", action="store_true", help="Run one scheduling pass")
    parser.add_argument("--at", help="Synthetic UTC clock; start requires --once")
    parser.add_argument("--operations", type=Path, help="Optional local checkpoint settings")
    args = parser.parse_args(argv)
    if args.once and args.command != "start":
        parser.error("--once is only for start")
    if args.at and not (
        args.command == "analyze" or args.command == "start" and args.once
    ):
        parser.error("--at is only for simulated start --once or analyze")
    root = args.experiment.resolve()
    checkpoint = None
    if args.operations:
        if args.command != "start" or args.at:
            parser.error("--operations requires start with the real clock")
        from .operations import Checkpoint, settings
        checkpoint = Checkpoint(settings(args.operations))
    if args.command == "init":
        with RunnerLock(root):
            immutable(
                root / "protocol/scheduler.json", json_bytes(default_settings(root))
            )
        result = {
            "configuration": str(root / "protocol/scheduler.json"),
            "mode": "simulation",
            "preflight": "unconfigured",
        }
    elif args.command == "analyze":
        with RunnerLock(root):
            result = analyze(root, workers_stopped=True, as_of_utc=args.at)
    elif args.command in ("stop", "status"):
        scheduler = Scheduler(root)
        try:
            if args.command == "stop":
                scheduler.stop()
            result = scheduler.status()
        finally:
            scheduler.close()
    else:
        with RunnerLock(root):
            scheduler = Scheduler(root)
            try:
                if args.command == "check":
                    check = scheduler.db.execute("PRAGMA integrity_check").fetchone()[0]
                    if check != "ok":
                        raise ValueError("SQLite integrity check failed")
                    result = {
                        "sqlite": check,
                        "reconciliation": scheduler.recover(),
                        **scheduler.status(),
                    }
                else:
                    scheduler.recover()
                    result = scheduler.plan()
                    if args.command == "start":
                        scheduler.resume()
                        with termination_event() as stop_event:
                            try:
                                while (
                                    not scheduler.stopped() and not stop_event.is_set()
                                ):
                                    result = scheduler.tick(
                                        args.at, stop_event=stop_event
                                    )
                                    if checkpoint is not None:
                                        checkpoint.update(scheduler)
                                    if args.once or not any(
                                        counts.get("pending", 0) + counts.get("held", 0)
                                        for counts in result["events"].values()
                                    ):
                                        break
                                    stop_event.wait(scheduler.settings["poll_seconds"])
                            except KeyboardInterrupt:
                                stop_event.set()
                            finally:
                                if stop_event.is_set():
                                    scheduler.stop()
                        result = scheduler.status()
            finally:
                scheduler.close()
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False), flush=True)
    return result


if __name__ == "__main__":
    main()
