"""Archive public HTTP responses. Retain incomplete pairs and refuse to overwrite them."""

import argparse
import concurrent.futures
import hashlib
import json
import os
import tempfile
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path
from .configuration import read_json


def now():
    return datetime.now(timezone.utc).isoformat()


def durable_write(path, content):
    with path.open("xb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())


def encode(value):
    return (
        json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    ).encode("utf-8")


def pending_write(directory, content):
    # Short names avoid exceeding Windows path limits in nested outcome folders.
    fd, name = tempfile.mkstemp(prefix=".fetch-", suffix=".pending", dir=directory)
    with os.fdopen(fd, "wb") as stream:
        stream.write(content)
        stream.flush()
        os.fsync(stream.fileno())
    return Path(name)


def fetch(root, spec):
    root = Path(root).resolve()
    path = (root / spec["path"]).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Collection path leaves input root")
    path.parent.mkdir(parents=True, exist_ok=True)
    meta = path.with_name(path.name + ".provenance.json")
    lock = path.with_name(path.name + ".collect.lock")
    try:
        durable_write(lock, encode({"started_at": now(), "pid": os.getpid()}))
    except FileExistsError as error:
        raise ValueError(
            "Collection is active or interrupted; inspect existing lock: " + str(lock)
        ) from error
    try:
        if path.exists() != meta.exists():
            raise ValueError(
                "Incomplete input pair retained; inspect it and collect into a new snapshot path"
            )
        if path.exists():
            record = read_json(meta)
            raw = path.read_bytes()
            if (
                hashlib.sha256(raw).hexdigest() != record["sha256"]
                or len(raw) != record["bytes"]
                or record["url"] != spec["url"]
            ):
                raise ValueError("Saved input or its URL changed: " + str(path))
            return {"path": spec["path"], "status": record["status"], "cached": True}
        started = now()
        attempt = uuid.uuid4().hex
        try:
            request = urllib.request.Request(
                spec["url"],
                headers={
                    "User-Agent": "PMAF-research/0.2 (public statistical data collection)"
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=90) as response:
                    body, status, headers, final = (
                        response.read(),
                        response.status,
                        dict(response.headers),
                        response.url,
                    )
            except urllib.error.HTTPError as error:
                with error:
                    body, status, headers, final = (
                        error.read(),
                        error.code,
                        dict(error.headers),
                        error.url,
                    )
            record = {
                "url": spec["url"],
                "final_url": final,
                "requested_at": started,
                "retrieved_at": now(),
                "status": status,
                "bytes": len(body),
                "sha256": hashlib.sha256(body).hexdigest(),
                "response_date": headers.get("Date"),
                "content_type": headers.get("Content-Type"),
            }
            raw_tmp = pending_write(path.parent, body)
            meta_tmp = pending_write(path.parent, encode(record))
            # A pair of renames is not a transaction. Interrupted pairs and pending
            # files are retained; a later call must not silently fetch over them.
            os.replace(raw_tmp, path)
            os.replace(meta_tmp, meta)
            return {"path": spec["path"], "status": status, "bytes": len(body)}
        except Exception as error:
            record = {
                "path": spec["path"],
                "url": spec["url"],
                "status": "ERROR",
                "requested_at": started,
                "failed_at": now(),
                "error_type": type(error).__name__,
                "error": str(error),
            }
            durable_write(
                path.with_name(path.name + "." + attempt + ".error.json"),
                encode(record),
            )
            return record
    finally:
        lock.unlink()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--requests", type=Path, required=True)
    parser.add_argument("--inputs", type=Path, required=True)
    args = parser.parse_args()
    jobs = read_json(args.requests)
    paths = [(args.inputs / job["path"]).resolve() for job in jobs]
    if len(set(paths)) != len(paths):
        raise ValueError("Duplicate destinations in request list")
    failed = False
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        for result in pool.map(lambda spec: fetch(args.inputs, spec), jobs):
            print(json.dumps(result), flush=True)
            failed |= result["status"] != 200
    raise SystemExit(int(failed))


if __name__ == "__main__":
    main()
