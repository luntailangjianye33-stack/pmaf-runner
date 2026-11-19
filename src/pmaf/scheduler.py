"""Persistent scheduling for the gated prototype, with synthetic model execution.

No configuration here can enable paid calls or unfreeze the prototype QB.
"""

import copy
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
import os

from .accounts import digest, inside, json_bytes, prepare_preview
from .configuration import load_experiment, read_json, utc_time
from .preflight import check as check_preflight
from .providers.mock import SimulationClock, SCENARIOS
from .resolve import accounts_for_experiment, load_outcome, resolve_target, now_utc
from .run import run_mock
from .score import score_run
from .store import Store, IntegrityError


def stamp(t):
    return t.isoformat().replace("+00:00", "Z")


def default_settings(experiment):
    config = load_experiment(Path(experiment) / "protocol/experiment_config.yaml")
    return {
        "schema_version": "0.6.0",
        "mode": "simulation",
        "max_workers": 4,
        "poll_seconds": 1,
        "retry_seconds": 10,
        "preflight_max_age_seconds": 60,
        "max_transport_retries": config["execution"]["max_retries_on_transient_error"],
        "dispatch_tolerance_seconds": config["schedule"][
            "initial_dispatch_tolerance_seconds"
        ],
        "budget_limit_micros": int(
            config["budget"]["internal_stop_jpy_provisional"] * 1_000_000
        ),
        "reserve_per_request_micros": 1_000_000,
        "mock_cost_micros": 0,
        "mock_delay_seconds": 1,
        "mock_scenarios": ["normal"],
        "preflight": {"kind": "unconfigured"},
        "target_sources": {},
    }


class RunnerLockBusy(RuntimeError):
    """A live process currently holds the requested scheduling lock."""


class RunnerLock:
    """OS-owned local lock; released even if the process crashes. Never delete it."""

    def __init__(self, root):
        self.path = Path(root) / "runtime/scheduler.lock"

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open("a+b")
        self.file.seek(0, 2)
        if self.file.tell() == 0:
            self.file.write(b"0")
            self.file.flush()
        self.file.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            raise RunnerLockBusy("Another scheduler owns this experiment") from None
        return self

    def __exit__(self, *args):
        if os.name == "nt":
            import msvcrt

            self.file.seek(0)
            msvcrt.locking(self.file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        self.file.close()


class Scheduler:
    def __init__(self, experiment):
        self.root = Path(experiment).resolve()
        self.config_path = self.root / "protocol/scheduler.json"
        self.settings = read_json(self.config_path)
        c = self.settings
        if (
            set(c) != set(default_settings(self.root))
            or c["schema_version"] != "0.6.0"
            or c["mode"] != "simulation"
        ):
            raise ValueError(
                "Unsupported scheduler settings; paid execution remains disabled"
            )
        for key in (
            "max_workers",
            "poll_seconds",
            "retry_seconds",
            "preflight_max_age_seconds",
            "dispatch_tolerance_seconds",
            "budget_limit_micros",
            "reserve_per_request_micros",
        ):
            if type(c[key]) is not int or c[key] <= 0:
                raise ValueError("Expected a positive integer: " + key)
        for key in ("mock_cost_micros", "mock_delay_seconds", "max_transport_retries"):
            if type(c[key]) is not int or c[key] < 0:
                raise ValueError("Expected a nonnegative integer: " + key)
        if (
            c["max_workers"] > 32
            or c["mock_cost_micros"] > c["reserve_per_request_micros"]
            or c["mock_delay_seconds"] > 120
        ):
            raise ValueError("Unsupported concurrency or cost/delay bounds")
        if not c["mock_scenarios"] or any(
            x not in SCENARIOS for x in c["mock_scenarios"]
        ):
            raise ValueError("Invalid simulation scenario")
        self.runtime, accounts = accounts_for_experiment(self.root)
        self.accounts = {a["question_id"]: a for a in accounts}
        self.targets = {a["release_target_id"]: a for a in accounts}
        if not set(c["target_sources"]).issubset(self.targets):
            raise ValueError("Source target outside QB")
        self.experiment = load_experiment(self.root / "protocol/experiment_config.yaml")
        if (
            c["dispatch_tolerance_seconds"]
            != self.experiment["schedule"]["initial_dispatch_tolerance_seconds"]
            or c["max_transport_retries"]
            != self.experiment["execution"]["max_retries_on_transient_error"]
        ):
            raise ValueError("Scheduler disagrees with experiment rules")
        if c["budget_limit_micros"] > int(
            self.experiment["budget"]["internal_stop_jpy_provisional"] * 1_000_000
        ):
            raise ValueError("Scheduler budget exceeds experiment allocation")
        self.models = read_json(inside(self.root, self.runtime["models_path"]))[
            "models"
        ]
        self.store = Store(self.root, simulation=True)
        self.db = self.store.db
        self.db.executescript(
            """
          CREATE TABLE IF NOT EXISTS scheduler_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS schedule_jobs(
            id TEXT PRIMARY KEY, kind TEXT NOT NULL, ref TEXT NOT NULL,
            due TEXT NOT NULL, expires TEXT NOT NULL, state TEXT NOT NULL,
            next_at TEXT NOT NULL, tries INTEGER NOT NULL DEFAULT 0, reason TEXT);
          CREATE TABLE IF NOT EXISTS schedule_log(
            seq INTEGER PRIMARY KEY, event_id TEXT, at TEXT NOT NULL,
            state TEXT NOT NULL, reason TEXT, evidence TEXT);
          CREATE TABLE IF NOT EXISTS cost_reservations(
            event_id TEXT NOT NULL, trial INTEGER NOT NULL, reserved INTEGER NOT NULL,
            spent INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL,
            PRIMARY KEY(event_id,trial));
        """
        )
        self.pinned = {
            p.relative_to(self.root).as_posix(): digest(p.read_bytes())
            for p in (
                self.config_path,
                self.root / "protocol/runtime.json",
                self.root / "protocol/experiment_config.yaml",
                inside(self.root, self.runtime["models_path"]),
                inside(self.root, self.runtime["qb_path"]) / "manifest.json",
            )
        }
        pf = c["preflight"]
        if pf["kind"] == "fixture":
            p = inside(self.root, pf["path"])
            if digest(p.read_bytes()) != pf["sha256"]:
                raise ValueError("Preflight fixture hash mismatch")
            self.pinned[p.relative_to(self.root).as_posix()] = pf["sha256"]
        elif pf["kind"] == "official":
            if not isinstance(pf.get("statistics_urls"), dict) or not isinstance(
                pf.get("calendar_url"), str
            ):
                self.close()
                raise ValueError(
                    "Official preflight needs calendar_url and statistics_urls by target"
                )
        elif pf["kind"] != "unconfigured":
            self.close()
            raise ValueError("Unknown preflight kind")
        for source in c["target_sources"].values():
            for key in ("archive_path", "provenance_path"):
                if source.get(key):
                    p = inside(self.root, source[key])
                    self.pinned[p.relative_to(self.root).as_posix()] = digest(
                        p.read_bytes()
                    )
        pin = digest(json_bytes(self.pinned))
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO scheduler_meta VALUES (?,?)",
                ("inputs_sha256", pin),
            )
            self.db.execute(
                "INSERT OR IGNORE INTO scheduler_meta VALUES (?,?)", ("stop", "0")
            )
            self.db.execute(
                "INSERT OR IGNORE INTO scheduler_meta VALUES (?,?)", ("version", "1")
            )
        if (
            self.db.execute(
                "SELECT value FROM scheduler_meta WHERE key='inputs_sha256'"
            ).fetchone()[0]
            != pin
        ):
            self.close()
            raise ValueError("Pinned scheduler inputs changed; use a new experiment")

    def close(self):
        self.store.close()

    def verify(self):
        for name, value in self.pinned.items():
            if digest(inside(self.root, name).read_bytes()) != value:
                raise ValueError("Pinned scheduler input changed: " + name)

    @contextmanager
    def transaction(self):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            yield

    def log(self, event_id, now, state, reason=None, evidence=None):
        self.db.execute(
            "INSERT INTO schedule_log(event_id,at,state,reason,evidence) VALUES (?,?,?,?,?)",
            (event_id, now, state, reason, evidence),
        )

    def plan(self):
        self.verify()
        events = []
        repeats = self.experiment["question_counts"]["repetitions_per_model_question"]
        for a in self.accounts.values():
            t = a["time"]
            for m in self.models:
                for rep in range(1, repeats + 1):
                    rid = self.store.register(a["question_id"], m["config_id"], rep)
                    end = min(
                        utc_time(t["submission_deadline_utc"]),
                        utc_time(t["presentation_utc"])
                        + timedelta(
                            seconds=self.settings["dispatch_tolerance_seconds"]
                        ),
                    )
                    events.append(
                        (
                            "present:" + rid,
                            "presentation",
                            rid,
                            t["presentation_utc"],
                            stamp(end),
                        )
                    )
                    due = stamp(
                        utc_time(t["submission_deadline_utc"])
                        + timedelta(microseconds=1)
                    )
                    events.append(
                        (
                            "deadline:" + rid,
                            "deadline",
                            rid,
                            due,
                            t["resolution_deadline_utc"],
                        )
                    )
        for target, a in self.targets.items():
            t = a["time"]
            events.append(
                (
                    "outcome:" + target,
                    "outcome",
                    target,
                    t["scheduled_release_utc"],
                    stamp(
                        utc_time(t["scheduled_release_utc"])
                        + timedelta(
                            hours=self.experiment["schedule"][
                                "late_outcome_followup_hours"
                            ]
                        )
                    ),
                )
            )
            events.append(
                (
                    "preflight:" + target,
                    "preflight",
                    target,
                    stamp(utc_time(t["presentation_utc"]) - timedelta(days=1)),
                    t["presentation_utc"],
                )
            )
        with self.transaction():
            for eid, kind, ref, due, end in events:
                old = self.db.execute(
                    "SELECT kind,ref,due,expires FROM schedule_jobs WHERE id=?", (eid,)
                ).fetchone()
                if old and tuple(old) != (kind, ref, due, end):
                    raise IntegrityError("Schedule identity changed")
                self.db.execute(
                    "INSERT OR IGNORE INTO schedule_jobs(id,kind,ref,due,expires,state,next_at) VALUES (?,?,?,?,?,?,?)",
                    (eid, kind, ref, due, end, "pending", due),
                )
        return self.status()

    def stop(self):
        with self.transaction():
            self.db.execute("UPDATE scheduler_meta SET value='1' WHERE key='stop'")

    def stopped(self):
        return (
            self.db.execute(
                "SELECT value FROM scheduler_meta WHERE key='stop'"
            ).fetchone()[0]
            == "1"
        )

    def resume(self):
        with self.transaction():
            self.db.execute("UPDATE scheduler_meta SET value='0' WHERE key='stop'")

    def status(self):
        events = {}
        for row in self.db.execute(
            "SELECT kind,state,COUNT(*) n FROM schedule_jobs GROUP BY kind,state"
        ):
            events.setdefault(row["kind"], {})[row["state"]] = row["n"]
        budget = self.db.execute(
            "SELECT COALESCE(SUM(CASE WHEN state='reserved' THEN reserved ELSE 0 END),0),COALESCE(SUM(spent),0) FROM cost_reservations"
        ).fetchone()
        return {
            "mode": "simulation",
            "events": events,
            "stop_requested": self.stopped(),
            "budget": {
                "unit": "millionth_of_JPY",
                "cost_basis": "synthetic_test_only",
                "limit_micros": self.settings["budget_limit_micros"],
                "reserved_micros": budget[0],
                "spent_micros": budget[1],
            },
            "paid_model_calls": 0,
        }

    def finish(self, job, now, state, reason=None, evidence=None, next_at=None):
        with self.transaction():
            self.db.execute(
                "UPDATE schedule_jobs SET state=?,reason=?,next_at=? WHERE id=?",
                (state, reason, next_at or now, job["id"]),
            )
            self.log(job["id"], now, state, reason, evidence)

    def reserve(self, job, now):
        with self.transaction():
            if self.stopped():
                return False
            budget = self.status()["budget"]
            cost = self.settings["reserve_per_request_micros"]
            if (
                budget["spent_micros"] + budget["reserved_micros"] + cost
                > budget["limit_micros"]
            ):
                return False
            self.db.execute(
                "INSERT INTO cost_reservations VALUES (?,?,?,0,?)",
                (job["id"], job["tries"], cost, "reserved"),
            )
            self.log(job["id"], now, "reserved")
            return True

    def settle(self, job, spent):
        with self.transaction():
            self.db.execute(
                "UPDATE cost_reservations SET spent=?,state='settled' WHERE event_id=? AND trial=?",
                (spent, job["id"], job["tries"]),
            )

    def preflight(self, account, now):
        spec = self.settings["preflight"]
        if spec["kind"] == "official":
            spec = dict(
                spec,
                statistics_url=spec["statistics_urls"].get(
                    account["release_target_id"], ""
                ),
            )
        return check_preflight(self.root, account, spec, now)

    def process(self, job, clock):
        now = clock()
        if job["kind"] == "deadline":
            state = self.store.summary(job["ref"])
            if state["status"] not in ("accepted", "invalid"):
                self.store.mark_missing(job["ref"], now)
            self.finish(job, now, "completed")
            return
        if job["kind"] == "preflight":
            report, path = self.preflight(self.targets[job["ref"]], now)
            self.finish(
                job,
                clock(),
                "completed" if report["status"] == "clear" else "held",
                report["reason"],
                path,
                next_at=stamp(
                    utc_time(clock())
                    + timedelta(seconds=self.settings["retry_seconds"])
                ),
            )
            return
        if job["kind"] == "outcome":
            self.outcome(job, clock)
            return
        request = self.store.request(job["ref"])
        a = self.accounts[request["question_id"]]
        state = self.store.summary(job["ref"])
        if state["status"] in (
            "accepted",
            "invalid",
            "uncertain",
            "in_flight",
            "missing",
        ):
            self.finish(
                job,
                now,
                "completed" if state["status"] == "accepted" else state["status"],
            )
            return
        if (
            state["status"] == "transport_error"
            and len(state["attempts"]) > self.settings["max_transport_retries"]
        ):
            self.finish(job, now, "failed", "retry_limit")
            return
        report, path = self.preflight(a, now)
        now = clock()
        age = (utc_time(now) - utc_time(report["checked_at_utc"])).total_seconds()
        if (
            report["status"] != "clear"
            or not 0 <= age <= self.settings["preflight_max_age_seconds"]
        ):
            self.finish(
                job,
                now,
                "held",
                report["reason"] or "stale_preflight",
                path,
                stamp(
                    utc_time(now) + timedelta(seconds=self.settings["retry_seconds"])
                ),
            )
            return
        # Recheck the actual dispatch time after the network/preflight wait.
        end = utc_time(a["time"]["submission_deadline_utc"])
        if utc_time(now) >= end or (
            not state["attempts"] and utc_time(now) > utc_time(job["expires"])
        ):
            self.finish(job, now, "expired", "dispatch_window_elapsed", path)
            return
        if self.stopped():
            self.finish(job, now, "pending", "stop_requested", path)
            return
        if not self.reserve(job, now):
            self.finish(job, now, "budget_blocked", "budget_or_stop", path)
            return
        scenarios = self.settings["mock_scenarios"]
        attempt_number = len(state["attempts"])
        scenario = scenarios[min(attempt_number, len(scenarios) - 1)]
        timeout = min(120, (end - utc_time(now)).total_seconds())
        result = run_mock(
            self.root,
            request["question_id"],
            request["model_config_id"],
            request["repetition"],
            scenario=scenario,
            delay_seconds=self.settings["mock_delay_seconds"],
            clock=SimulationClock(now),
            retry=bool(attempt_number),
            timeout_seconds=timeout,
        )
        status = result["status"]
        if status == "transport_error":
            self.settle(job, 0)
            if len(result["attempts"]) <= self.settings["max_transport_retries"]:
                self.finish(
                    job,
                    clock(),
                    "pending",
                    "confirmed_not_sent",
                    path,
                    stamp(
                        utc_time(clock())
                        + timedelta(seconds=self.settings["retry_seconds"])
                    ),
                )
            else:
                self.finish(job, clock(), "failed", "retry_limit", path)
        elif status == "uncertain":
            self.finish(
                job, clock(), "uncertain", "delivery_uncertain_cost_reserved", path
            )
        else:
            self.settle(job, self.settings["mock_cost_micros"])
            self.finish(
                job,
                clock(),
                "completed" if status == "accepted" else status,
                status if status != "accepted" else None,
                path,
            )

    def outcome(self, job, clock):
        target = job["ref"]
        source = self.settings["target_sources"].get(target)
        outcome = load_outcome(self.root, target)
        if not outcome or outcome["status"] != "resolved":
            if source is None:
                self.finish(
                    job,
                    clock(),
                    "held",
                    "release_source_not_configured",
                    next_at=stamp(
                        utc_time(clock())
                        + timedelta(seconds=self.settings["retry_seconds"])
                    ),
                )
                return
            kwargs = {}
            if source.get("archive_path"):
                kwargs.update(
                    archived_source=inside(self.root, source["archive_path"]),
                    archived_provenance=inside(self.root, source["provenance_path"]),
                )
            outcome = resolve_target(
                self.root,
                target,
                source["url"],
                attempt_id="scheduled-" + str(job["tries"]),
                clock=clock,
                **kwargs,
            )
        if outcome["status"] != "resolved":
            self.finish(
                job,
                clock(),
                "held",
                outcome["reason"],
                next_at=stamp(
                    utc_time(clock())
                    + timedelta(seconds=self.settings["retry_seconds"])
                ),
            )
            return
        # Corresponding response windows have closed; score only this target.
        for a in self.accounts.values():
            if a["release_target_id"] != target:
                continue
            for m in self.models:
                for rep in range(
                    1,
                    self.experiment["question_counts"]["repetitions_per_model_question"]
                    + 1,
                ):
                    request = prepare_preview(
                        self.root, a["question_id"], m["config_id"], rep
                    )
                    score_run(
                        self.store,
                        request,
                        a,
                        outcome,
                        scored_at_utc=clock(),
                        dispatch_tolerance=self.settings["dispatch_tolerance_seconds"],
                    )
        self.finish(job, clock(), "completed")

    def recover(self):
        """Owner must hold RunnerLock with no workers; never replay uncertain calls."""
        self.verify()
        report = self.store.reconcile(workers_stopped=True)
        if report["unindexed_files"]:
            raise IntegrityError("Inspect unindexed submission files before resuming")
        jobs = self.db.execute(
            "SELECT * FROM schedule_jobs WHERE state='running' OR kind='presentation'"
        ).fetchall()
        for row in jobs:
            job = dict(row)
            state = job["state"]
            charge = None
            if job["kind"] == "presentation":
                result = self.store.summary(job["ref"])
                if result["status"] in ("accepted", "invalid"):
                    state = "completed" if result["status"] == "accepted" else "invalid"
                    charge = self.settings["mock_cost_micros"]
                elif result["status"] in ("uncertain", "in_flight"):
                    state = "uncertain"
                elif result["status"] == "missing":
                    state = "expired"
                elif job["state"] == "running":
                    state = "pending"
                    charge = 0
            elif job["state"] == "running":
                state = "pending"
            if charge is not None:
                self.settle(job, charge)
            if state != job["state"]:
                self.finish(
                    job,
                    now_utc(),
                    state,
                    "restart_reconciliation",
                    next_at=job["next_at"],
                )
        return report

    def claim(self, now, excluded):
        with self.transaction():
            if self.stopped():
                return None
            # Datetimes are compared as UTC values, never lexicographically.
            jobs = self.db.execute(
                "SELECT * FROM schedule_jobs WHERE state IN ('pending','held') ORDER BY due,id"
            ).fetchall()
            for row in jobs:
                job = dict(row)
                if (
                    job["id"] in excluded
                    or utc_time(job["due"]) > utc_time(now)
                    or utc_time(job["next_at"]) > utc_time(now)
                ):
                    continue
                expires = job["expires"]
                if job["kind"] == "presentation":
                    request = self.store.request(job["ref"])
                    state = self.store.summary(job["ref"])
                    if state["attempts"]:
                        expires = self.accounts[request["question_id"]]["time"][
                            "submission_deadline_utc"
                        ]
                if job["kind"] != "deadline" and utc_time(now) > utc_time(expires):
                    self.db.execute(
                        "UPDATE schedule_jobs SET state='expired',reason='window_elapsed' WHERE id=?",
                        (job["id"],),
                    )
                    self.log(job["id"], now, "expired", "window_elapsed")
                    continue
                self.db.execute(
                    "UPDATE schedule_jobs SET state='running',tries=tries+1 WHERE id=?",
                    (job["id"],),
                )
                job["tries"] += 1
                self.log(job["id"], now, "running")
                return job
        return None

    def tick(self, at=None, *, stop_event=None):
        self.verify()
        if at:
            utc_time(at)
        clock = (lambda: at) if at else now_utc
        submitted = set()

        def worker(job):
            # Share validated immutable inputs, never a SQLite connection.
            s = copy.copy(self)
            s.store = Store(self.root, simulation=True)
            s.db = s.store.db
            try:
                s.verify()
                s.process(job, clock)
            except Exception as error:
                # Retain any reservation and original attempt; recovery reconciles it.
                s.finish(job, clock(), "error", type(error).__name__)
                raise
            finally:
                s.close()

        with ThreadPoolExecutor(max_workers=self.settings["max_workers"]) as pool:
            active = set()
            while True:
                if stop_event is not None and stop_event.is_set():
                    self.stop()
                while len(active) < self.settings["max_workers"]:
                    if stop_event is not None and stop_event.is_set():
                        self.stop()
                        break
                    job = self.claim(clock(), submitted)
                    if job is None:
                        break
                    submitted.add(job["id"])
                    active.add(pool.submit(worker, job))
                if not active:
                    break
                done, active = wait(active, timeout=0.2, return_when=FIRST_COMPLETED)
                for future in done:
                    future.result()
        return self.status()
