"""Offline submission store. Files are immutable; SQLite indexes their state.

Stage 2 accepts simulation records only. It never sends requests to a provider.
Run reconcile(workers_stopped=True) before resuming after an interrupted process.
"""

import math
import os
from pathlib import Path
import sqlite3
import tempfile

from .accounts import digest, json_bytes, prepare_preview
from .configuration import loads, read_json, utc_time, validate_record


class IntegrityError(ValueError):
    """Saved records are missing, conflicting, or inconsistent."""


def immutable(path, data):
    """Flush a temporary file, then publish without replacing an existing file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != data:
            raise IntegrityError(f"Conflicting record: {path}")
        return
    fd, temp = tempfile.mkstemp(prefix=".pending-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.link(temp, path)
        except FileExistsError:
            if path.read_bytes() != data:
                raise IntegrityError(f"Conflicting record: {path}")
        if os.name != "nt":
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    finally:
        os.unlink(temp)


def assess(
    request, answer, started, received, actual_release=None, provider_error=None
):
    """Validate one response; the submission deadline is inclusive."""
    body = loads(request["payload"]["messages"][1]["content"])
    schedule, contract = body["schedule"], body["response_contract"]
    t, c = (
        utc_time(schedule[k]) for k in ("presentation_utc", "submission_deadline_utc")
    )
    r, s = utc_time(received), utc_time(started)
    if r < s or s < t:
        return {"status": "invalid", "value": None, "reason": "invalid_receipt_time"}
    if r > c:
        return {"status": "invalid", "value": None, "reason": "after_deadline"}
    if actual_release is not None and r >= utc_time(actual_release):
        return {"status": "invalid", "value": None, "reason": "not_before_publication"}
    if provider_error is not None:
        return {"status": "invalid", "value": None, "reason": provider_error}
    try:
        parsed = loads(answer)
    except (ValueError, TypeError, RecursionError):
        return {"status": "invalid", "value": None, "reason": "invalid_json"}
    field = contract["field"]
    if field not in ("value", "probability", "prediction"):
        raise ValueError("Unsupported response field")
    if not isinstance(parsed, dict) or set(parsed) != {field}:
        reason = "invalid_structure"
    elif type(parsed[field]) not in (float, int):
        reason = "not_a_number"
    else:
        value = parsed[field]
        try:
            finite = math.isfinite(value)
        except OverflowError:
            finite = False
        if not finite:
            reason = "not_finite"
        elif (contract["minimum"] is not None and value < contract["minimum"]) or (
            contract["maximum"] is not None and value > contract["maximum"]
        ):
            reason = "out_of_range"
        else:
            return {"status": "accepted", "value": value, "reason": None}
    return {"status": "invalid", "value": None, "reason": reason}


def exchange_error(exchange):
    if exchange is None:
        return None
    validate_record("exchange", exchange)
    if digest(json_bytes(exchange["wire_request"])) != exchange["wire_request_sha256"]:
        raise IntegrityError("Wire request digest mismatch")
    from .providers.protocol import endpoint

    if exchange["endpoint"] != endpoint(exchange["provider"], exchange["api_model_id"]):
        raise IntegrityError("Unapproved exchange endpoint")
    return exchange["error_code"]


class Store:
    def __init__(self, experiment, *, simulation):
        if simulation is not True:
            raise ValueError("Stage 2 is simulation-only")
        self.root = Path(experiment).resolve()
        for part in ("runtime", "submissions"):
            self.path(part).mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(self.path("runtime/jobs.sqlite"), timeout=10)
        self.db.row_factory = sqlite3.Row
        if self.db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
            self.db.close()
            raise IntegrityError("Unsupported ledger schema version")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS jobs (
                run_id TEXT PRIMARY KEY, request_sha256 TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS attempts (
                run_id TEXT NOT NULL REFERENCES jobs(run_id),
                attempt INTEGER NOT NULL, state TEXT NOT NULL,
                start_sha256 TEXT NOT NULL, receipt_sha256 TEXT,
                acceptance TEXT, value REAL, reason TEXT,
                PRIMARY KEY(run_id, attempt));
            CREATE TABLE IF NOT EXISTS closures (
                run_id TEXT PRIMARY KEY REFERENCES jobs(run_id),
                closure_sha256 TEXT NOT NULL);
        """
        )
        expected = {
            "jobs": ["run_id", "request_sha256"],
            "attempts": [
                "run_id",
                "attempt",
                "state",
                "start_sha256",
                "receipt_sha256",
                "acceptance",
                "value",
                "reason",
            ],
            "closures": ["run_id", "closure_sha256"],
        }
        for table, columns in expected.items():
            if [
                row[1] for row in self.db.execute(f"PRAGMA table_info({table})")
            ] != columns:
                self.db.close()
                raise IntegrityError("Incompatible ledger layout; migrate explicitly")
        self.db.execute("PRAGMA user_version=1")

    def close(self):
        self.db.close()

    def path(self, relative):
        target = self.root / relative
        if not target.is_relative_to(self.root) or target.resolve() != target:
            raise IntegrityError("Unsafe record path (traversal or linked directory)")
        return target

    def runpath(self, run_id, suffix):
        if len(run_id) != 64 or any(c not in "0123456789abcdef" for c in run_id):
            raise ValueError("Invalid run ID")
        return self.path(f"submissions/{run_id}/{suffix}")

    def request(self, run_id):
        path = self.runpath(run_id, "request.json")
        record = validate_record("request", read_json(path))
        expected = prepare_preview(
            self.root,
            record["question_id"],
            record["model_config_id"],
            record["repetition"],
        )
        if record != expected or record["run_id"] != run_id:
            raise IntegrityError("Request differs from pinned QB or configuration")
        row = self.db.execute("SELECT * FROM jobs WHERE run_id=?", (run_id,)).fetchone()
        if row and row["request_sha256"] != digest(path.read_bytes()):
            raise IntegrityError("Request file changed")
        return record

    def register(self, question_id, model_config_id, repetition=1):
        record = prepare_preview(self.root, question_id, model_config_id, repetition)
        run_id, data = record["run_id"], json_bytes(record)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            immutable(self.runpath(run_id, "request.json"), data)
            self.request(run_id)
            self.db.execute(
                "INSERT OR IGNORE INTO jobs VALUES (?,?)", (run_id, digest(data))
            )
        return run_id

    def start_attempt(self, run_id, started_at_utc, *, retry=False):
        request = self.request(run_id)
        times = loads(request["payload"]["messages"][1]["content"])["schedule"]
        if (
            not utc_time(times["presentation_utc"])
            <= utc_time(started_at_utc)
            < utc_time(times["submission_deadline_utc"])
        ):
            raise ValueError("Attempt must start during the response window")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.runpath(run_id, "closure.json").exists():
                raise ValueError("Run is closed")
            rows = self.db.execute(
                "SELECT * FROM attempts WHERE run_id=? ORDER BY attempt", (run_id,)
            ).fetchall()
            if rows and (not retry or rows[-1]["state"] != "transport_error"):
                raise ValueError("Retry requires a confirmed-not-sent transport error")
            if rows:
                prior = rows[-1]
                saved = self.runpath(
                    run_id, f"attempts/{prior['attempt']:04d}/receipt.json"
                )
                if (
                    not saved.is_file()
                    or digest(saved.read_bytes()) != prior["receipt_sha256"]
                ):
                    raise IntegrityError(
                        "Previous failure record is missing or changed"
                    )
                previous = read_json(saved)
                if not previous["confirmed_not_sent"] or utc_time(
                    started_at_utc
                ) < utc_time(previous["response"]["started_at_utc"]):
                    raise ValueError(
                        "Retry precedes previous attempt or delivery is uncertain"
                    )
            attempt = len(rows) + 1
            start = {
                "mode": "simulation",
                "run_id": run_id,
                "attempt": attempt,
                "started_at_utc": started_at_utc,
            }
            path = self.runpath(run_id, f"attempts/{attempt:04d}/start.json")
            if path.exists():
                raise IntegrityError("Unindexed attempt exists; reconcile first")
            data = json_bytes(start)
            immutable(path, data)
            self.db.execute(
                "INSERT INTO attempts VALUES (?,?,?,?,NULL,NULL,NULL,NULL)",
                (run_id, attempt, "in_flight", digest(data)),
            )
        return attempt

    def finish_attempt(
        self,
        run_id,
        attempt,
        *,
        received_at_utc=None,
        raw_response=None,
        answer_text=None,
        status="received",
        error=None,
        confirmed_not_sent=False,
        provider_request_id=None,
        usage=None,
        cost_jpy=None,
        actual_release_utc=None,
        exchange=None,
    ):
        request = self.request(run_id)
        provider_error = exchange_error(exchange)
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            row = self.db.execute(
                "SELECT * FROM attempts WHERE run_id=? AND attempt=?", (run_id, attempt)
            ).fetchone()
            if row is None:
                raise ValueError("Attempt was not started")
            base = f"attempts/{attempt:04d}"
            start_path = self.runpath(run_id, f"{base}/start.json")
            if digest(start_path.read_bytes()) != row["start_sha256"]:
                raise IntegrityError("Start record changed")
            start = read_json(start_path)
            if status == "transport_error" and not confirmed_not_sent:
                raise ValueError("Uncertain delivery must use status='uncertain'")
            if status == "received":
                if confirmed_not_sent:
                    raise ValueError("A received response cannot be marked not sent")
                if not isinstance(raw_response, bytes) or not isinstance(
                    answer_text, str
                ):
                    raise ValueError(
                        "Received response requires raw bytes and extracted answer text"
                    )
                decision = assess(
                    request,
                    answer_text,
                    start["started_at_utc"],
                    received_at_utc,
                    actual_release_utc,
                    provider_error,
                )
            else:
                if any(
                    x is not None
                    for x in (
                        answer_text,
                        received_at_utc,
                        actual_release_utc,
                    )
                ):
                    raise ValueError(
                        "Use received status to retain a received response"
                    )
                if raw_response is not None and (
                    not isinstance(raw_response, bytes)
                    or exchange is None
                    or status != "uncertain"
                ):
                    raise ValueError("Partial raw bytes require an uncertain exchange")
                decision = {"status": "unsubmitted", "value": None, "reason": status}
            raw_path = (
                f"submissions/{run_id}/{base}/response.bin"
                if raw_response is not None
                else None
            )
            response = validate_record(
                "response",
                {
                    "schema_version": "0.2.0",
                    "run_id": run_id,
                    "attempt": attempt,
                    "started_at_utc": start["started_at_utc"],
                    "received_at_utc": received_at_utc,
                    "provider_request_id": provider_request_id,
                    "status": status,
                    "raw_response_path": raw_path,
                    "raw_response_sha256": (
                        digest(raw_response) if raw_response is not None else None
                    ),
                    "error": error,
                    "usage": usage,
                    "cost_jpy": cost_jpy,
                },
            )
            receipt = {
                "schema_version": "0.4.0" if exchange is not None else "0.3.0",
                "mode": "simulation",
                "response": response,
                "answer_sha256": (
                    digest(answer_text.encode("utf-8"))
                    if answer_text is not None
                    else None
                ),
                "actual_release_utc": actual_release_utc,
                "confirmed_not_sent": confirmed_not_sent,
                "decision": decision,
            }
            if exchange is not None:
                receipt["exchange"] = exchange
            validate_record("submission", receipt)
            marker = self.runpath(run_id, f"{base}/receipt.json")
            if row["state"] != "in_flight" and not marker.exists():
                raise IntegrityError(
                    "Attempt is uncertain; do not replace it with a reconstructed receipt"
                )
            if raw_response is not None:
                immutable(self.path(raw_path), raw_response)
            if answer_text is not None:
                immutable(
                    self.runpath(run_id, f"{base}/answer.txt"),
                    answer_text.encode("utf-8"),
                )
            immutable(marker, json_bytes(receipt))
            self._index_receipt(run_id, attempt, receipt, marker)
        return decision

    def _index_receipt(self, run_id, attempt, receipt, marker):
        response = receipt["response"]
        decision = receipt["decision"]
        self.db.execute(
            "UPDATE attempts SET state=?, receipt_sha256=?, acceptance=?, value=?, reason=? WHERE run_id=? AND attempt=?",
            (
                response["status"],
                digest(marker.read_bytes()),
                decision["status"],
                float(decision["value"]) if decision["value"] is not None else None,
                decision["reason"],
                run_id,
                attempt,
            ),
        )

    def summary(self, run_id):
        """Read the ledger after successful writes/reconciliation; no network calls."""
        request = self.request(run_id)
        attempts = [
            dict(row)
            for row in self.db.execute(
                "SELECT attempt,state,acceptance,value,reason FROM attempts WHERE run_id=? ORDER BY attempt",
                (run_id,),
            )
        ]
        closed = (
            self.db.execute(
                "SELECT 1 FROM closures WHERE run_id=?", (run_id,)
            ).fetchone()
            is not None
        )
        last = attempts[-1] if attempts else None
        status = (
            last["acceptance"]
            if last and last["state"] == "received"
            else "missing" if closed else last["state"] if last else "pending"
        )
        return {
            "run_id": run_id,
            "question_id": request["question_id"],
            "model_config_id": request["model_config_id"],
            "repetition": request["repetition"],
            "mode": "simulation",
            "status": status,
            "deadline_missing_recorded": closed,
            "value": last["value"] if last and status == "accepted" else None,
            "attempts": attempts,
        }

    def mark_missing(self, run_id, checked_at_utc):
        """Record the first missing observation; later checks preserve its time."""
        request = self.request(run_id)
        times = loads(request["payload"]["messages"][1]["content"])["schedule"]
        if utc_time(checked_at_utc) <= utc_time(times["submission_deadline_utc"]):
            raise ValueError("Wait until after the inclusive deadline")
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            path = self.runpath(run_id, "closure.json")
            saved = self.db.execute(
                "SELECT closure_sha256 FROM closures WHERE run_id=?", (run_id,)
            ).fetchone()
            if saved:
                if (
                    not path.is_file()
                    or digest(path.read_bytes()) != saved["closure_sha256"]
                ):
                    raise IntegrityError("Closure is missing or changed")
                return
            if path.exists():
                raise IntegrityError(
                    "Unindexed closure exists; reconcile before closing"
                )
            if self.db.execute(
                "SELECT 1 FROM attempts WHERE run_id=? AND state='received'", (run_id,)
            ).fetchone():
                raise ValueError(
                    "A response already exists; it is accepted or invalid, not missing"
                )
            for row in self.db.execute(
                "SELECT * FROM attempts WHERE run_id=?", (run_id,)
            ):
                if (
                    not row["receipt_sha256"]
                    and self.runpath(
                        run_id, f"attempts/{row['attempt']:04d}/receipt.json"
                    ).exists()
                ):
                    raise IntegrityError(
                        "Unindexed receipt exists; reconcile before closing"
                    )
            record = {
                "mode": "simulation",
                "run_id": run_id,
                "status": "missing",
                "checked_at_utc": checked_at_utc,
                "value": None,
            }
            immutable(path, json_bytes(record))
            self.db.execute(
                "INSERT OR IGNORE INTO closures VALUES (?,?)",
                (run_id, digest(path.read_bytes())),
            )

    def reconcile(self, *, workers_stopped=False):
        """Index complete records; incomplete attempts remain uncertain, never resent.

        Caller must stop all workers first. An integrity failure rolls back the DB
        changes; original files are retained for inspection.
        """
        if workers_stopped is not True:
            raise ValueError("Stop workers before reconciliation")
        counts = {
            "runs": 0,
            "receipts": 0,
            "uncertain": 0,
            "missing": 0,
            "unindexed_files": [],
        }
        known = set()
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            for row in self.db.execute("SELECT run_id FROM jobs").fetchall():
                if not self.runpath(row["run_id"], "request.json").is_file():
                    raise IntegrityError("Indexed request file is missing")
            for directory in sorted(self.path("submissions").iterdir()):
                if not directory.is_dir() or not (directory / "request.json").exists():
                    continue
                run_id = directory.name
                request = self.request(run_id)
                request_path = self.runpath(run_id, "request.json")
                known.add(request_path)
                self.db.execute(
                    "INSERT OR IGNORE INTO jobs VALUES (?,?)",
                    (run_id, digest(request_path.read_bytes())),
                )
                counts["runs"] += 1
                starts = sorted(directory.glob("attempts/*/start.json"))
                indexed = self.db.execute(
                    "SELECT attempt FROM attempts WHERE run_id=?", (run_id,)
                ).fetchall()
                for row in indexed:
                    if not self.runpath(
                        run_id, f"attempts/{row['attempt']:04d}/start.json"
                    ).exists():
                        raise IntegrityError("Indexed start record is missing")
                previous_state = None
                previous_start = None
                for number, start_path in enumerate(starts, 1):
                    start_path = self.runpath(
                        run_id, f"attempts/{number:04d}/start.json"
                    )
                    start = read_json(start_path)
                    if start != {
                        "mode": "simulation",
                        "run_id": run_id,
                        "attempt": number,
                        "started_at_utc": start.get("started_at_utc"),
                    }:
                        raise IntegrityError("Invalid attempt identity")
                    times = loads(request["payload"]["messages"][1]["content"])[
                        "schedule"
                    ]
                    if (
                        not utc_time(times["presentation_utc"])
                        <= utc_time(start["started_at_utc"])
                        < utc_time(times["submission_deadline_utc"])
                    ):
                        raise IntegrityError("Start time outside response window")
                    if number > 1 and (
                        previous_state != "transport_error"
                        or utc_time(start["started_at_utc"]) < utc_time(previous_start)
                    ):
                        raise IntegrityError(
                            "Unexpected retry after a completed or uncertain attempt"
                        )
                    previous_start = start["started_at_utc"]
                    previous_state = "uncertain"
                    known.add(start_path)
                    old = self.db.execute(
                        "SELECT * FROM attempts WHERE run_id=? AND attempt=?",
                        (run_id, number),
                    ).fetchone()
                    if old and old["start_sha256"] != digest(start_path.read_bytes()):
                        raise IntegrityError("Start record changed")
                    self.db.execute(
                        "INSERT OR IGNORE INTO attempts VALUES (?,?,?,?,NULL,NULL,NULL,NULL)",
                        (run_id, number, "uncertain", digest(start_path.read_bytes())),
                    )
                    marker = self.runpath(run_id, f"attempts/{number:04d}/receipt.json")
                    if not marker.exists():
                        if old and old["receipt_sha256"]:
                            raise IntegrityError("Indexed receipt is missing")
                        self.db.execute(
                            "UPDATE attempts SET state='uncertain' WHERE run_id=? AND attempt=?",
                            (run_id, number),
                        )
                        counts["uncertain"] += 1
                        continue
                    receipt = validate_record("submission", read_json(marker))
                    response = validate_record("response", receipt["response"])
                    if (
                        response["run_id"],
                        response["attempt"],
                        response["started_at_utc"],
                    ) != (run_id, number, start["started_at_utc"]):
                        raise IntegrityError("Receipt belongs to another attempt")
                    if (
                        old
                        and old["receipt_sha256"]
                        and old["receipt_sha256"] != digest(marker.read_bytes())
                    ):
                        raise IntegrityError("Receipt changed")
                    known.add(marker)
                    provider_error = exchange_error(receipt.get("exchange"))
                    if response["status"] == "received":
                        if receipt["confirmed_not_sent"]:
                            raise IntegrityError(
                                "Received response contradicts delivery record"
                            )
                        relative = (
                            f"submissions/{run_id}/attempts/{number:04d}/response.bin"
                        )
                        raw, answer = self.path(relative), self.runpath(
                            run_id, f"attempts/{number:04d}/answer.txt"
                        )
                        if (
                            response["raw_response_path"] != relative
                            or not raw.is_file()
                            or not answer.is_file()
                        ):
                            raise IntegrityError(
                                "Response files missing or incorrectly referenced"
                            )
                        if (
                            digest(raw.read_bytes()) != response["raw_response_sha256"]
                            or digest(answer.read_bytes()) != receipt["answer_sha256"]
                        ):
                            raise IntegrityError("Response or extracted answer changed")
                        decision = assess(
                            request,
                            answer.read_bytes().decode("utf-8"),
                            start["started_at_utc"],
                            response["received_at_utc"],
                            receipt["actual_release_utc"],
                            provider_error,
                        )
                        if receipt["decision"] != decision:
                            raise IntegrityError(
                                "Saved acceptance decision is inconsistent"
                            )
                        known.update((raw, answer))
                    elif (
                        response["status"] == "transport_error"
                        and not receipt["confirmed_not_sent"]
                    ):
                        raise IntegrityError(
                            "Transport error lacks confirmed-not-sent evidence"
                        )
                    if response["status"] != "received" and (
                        receipt["answer_sha256"] is not None
                        or receipt["actual_release_utc"] is not None
                        or receipt["decision"]
                        != {
                            "status": "unsubmitted",
                            "value": None,
                            "reason": response["status"],
                        }
                    ):
                        raise IntegrityError(
                            "Failure record contains an inconsistent answer"
                        )
                    if (
                        response["status"] != "received"
                        and response["raw_response_path"] is not None
                    ):
                        partial = self.runpath(
                            run_id, f"attempts/{number:04d}/response.bin"
                        )
                        if (
                            response["status"] != "uncertain"
                            or receipt.get("exchange") is None
                            or response["raw_response_path"]
                            != str(partial.relative_to(self.root)).replace("\\", "/")
                            or not partial.is_file()
                            or digest(partial.read_bytes())
                            != response["raw_response_sha256"]
                        ):
                            raise IntegrityError(
                                "Partial response missing or inconsistent"
                            )
                        known.add(partial)
                    previous_state = response["status"]
                    if response["status"] == "uncertain":
                        counts["uncertain"] += 1
                    self._index_receipt(run_id, number, receipt, marker)
                    counts["receipts"] += 1
                closure = self.runpath(run_id, "closure.json")
                saved = self.db.execute(
                    "SELECT * FROM closures WHERE run_id=?", (run_id,)
                ).fetchone()
                if saved and not closure.exists():
                    raise IntegrityError("Indexed closure is missing")
                if closure.exists():
                    value = read_json(closure)
                    times = loads(request["payload"]["messages"][1]["content"])[
                        "schedule"
                    ]
                    if value != {
                        "mode": "simulation",
                        "run_id": run_id,
                        "status": "missing",
                        "checked_at_utc": value.get("checked_at_utc"),
                        "value": None,
                    } or utc_time(value["checked_at_utc"]) <= utc_time(
                        times["submission_deadline_utc"]
                    ):
                        raise IntegrityError("Invalid missing-response record")
                    if saved and saved["closure_sha256"] != digest(
                        closure.read_bytes()
                    ):
                        raise IntegrityError("Closure changed")
                    self.db.execute(
                        "INSERT OR IGNORE INTO closures VALUES (?,?)",
                        (run_id, digest(closure.read_bytes())),
                    )
                    counts["missing"] += 1
                    known.add(closure)
            counts["unindexed_files"] = [
                str(p.relative_to(self.root))
                for p in sorted(self.path("submissions").rglob("*"))
                if p.is_file() and p not in known
            ]
        return counts
