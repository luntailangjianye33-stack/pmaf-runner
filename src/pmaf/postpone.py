"""Preserve the old inputs and prepare a separate, disabled postponement build.

Only experiment windows move. Official release dates are collected again, never
shifted. This is an archival snapshot, not a production-release certification.
"""
import argparse
import copy
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import shutil
import tempfile
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .build import dump, sha
from .configuration import load_experiment, read_json


def files(root):
    result = {}
    for path in sorted(Path(root).rglob("*")):
        if path.is_symlink():
            raise ValueError("Linked files are not supported")
        if path.is_file():
            result[path.relative_to(root).as_posix()] = sha(path)
    return result


def shifted(config, days, experiment_id):
    if isinstance(days, bool) or not isinstance(days, int) or days <= 0:
        raise ValueError("Delay must be a positive whole number of days")
    result = copy.deepcopy(config)
    delta = timedelta(days=days)
    for key in ("release_date_start_inclusive", "release_date_end_inclusive"):
        result["collection"][key] = (
            date.fromisoformat(config["collection"][key]) + delta
        ).isoformat()
    for key in ("operating_start_utc", "operating_end_utc"):
        result["schedule"][key] = (
            datetime.fromisoformat(config["schedule"][key].replace("Z", "+00:00"))
            + delta
        ).isoformat().replace("+00:00", "Z")
    result["execution"]["freeze_deadline_local"] = (
        datetime.fromisoformat(config["execution"]["freeze_deadline_local"]) + delta
    ).isoformat()
    result["execution"]["paid_execution_enabled"] = False
    result["execution"]["frozen_at_utc"] = None
    result["experiment_id"] = experiment_id
    result["status"] = "postponed_candidate_not_frozen"
    result["revised_on"] = datetime.now(timezone.utc).date().isoformat()
    # Prior expected counts are not a quota for a different release window.
    result["question_counts"]["count_status"] = "previous_estimate_recount_required"
    return result


def prepare(source, candidate, destination, days=7):
    source, candidate = Path(source).resolve(), Path(candidate).resolve()
    destination = Path(destination).absolute()
    if destination.exists() or any(destination.is_relative_to(p) for p in (source, candidate)):
        raise ValueError("Choose a new destination outside the old datasets")
    before = {"build_source": files(source), "old_candidate": files(candidate)}
    config = shifted(load_experiment(source/"protocol/experiment_config.yaml"),
                     days, destination.name)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".postpone-") as temp:
        root = Path(temp)/"result"
        for label, original in (("build_source", source), ("old_candidate", candidate)):
            shutil.copytree(original, root/"archive"/label)
            if files(root/"archive"/label) != before[label]:
                raise ValueError("Archive copy mismatch")
        dump(root/"archive/snapshot_manifest.json", {
            "kind": "archival_snapshot", "formal_production_freeze": False,
            "created_at_utc": datetime.now(timezone.utc).isoformat(),
            "files": before, "reason": "experiment postponed",
        })
        for name in ("inputs", "protocol"):
            shutil.copytree(source/name, root/"build"/name)
        # The fresh build never carries runtime state, answers, or an old QB.
        for name in ("runtime.json", "models.lock.json"):
            (root/"build/protocol"/name).unlink(missing_ok=True)
        dump(root/"build/protocol/experiment_config.yaml", config)
        settings = read_json(root/"build/protocol/build_settings.json")
        settings["bank_id"] += "_postponed_" + destination.name
        settings["formal_freeze"] = False
        dump(root/"build/protocol/build_settings.json", settings)
        requests = []
        fresh_paths = [Path("calendars/events.json")]
        fresh_paths += [p.relative_to(source/"inputs")
                        for p in (source/"inputs/histories").glob("*.json")
                        if not p.name.endswith(".provenance.json")]
        for rel in fresh_paths:
            raw = root/"build/inputs"/rel
            provenance = raw.with_name(raw.name + ".provenance.json")
            url = read_json(provenance)["url"]
            if rel.as_posix() == "calendars/events.json":
                parts = urlsplit(url)
                query = dict(parse_qsl(parts.query, keep_blank_values=True))
                # Local dates in the new November/December CET window.
                from zoneinfo import ZoneInfo
                start = date.fromisoformat(config["collection"]["release_date_start_inclusive"])
                end = date.fromisoformat(config["collection"]["release_date_end_inclusive"]) + timedelta(days=1)
                query["start"] = datetime.combine(start, datetime.min.time(), ZoneInfo("Europe/Luxembourg")).isoformat()
                query["end"] = datetime.combine(end, datetime.min.time(), ZoneInfo("Europe/Luxembourg")).isoformat()
                url = urlunsplit(parts._replace(query=urlencode(query)))
            requests.append({"path": rel.as_posix(), "url": url})
            raw.unlink()
            provenance.unlink()
        dump(root/"collection_requests.json", requests)
        dump(root/"postponement.json", {
            "delay_days": days, "dates_provisional": True,
            "official_release_dates_shifted": False,
            "archive_production_ready": False, "paid_execution_enabled": False,
            "cloud_applied": False, "old_sources": { "build": str(source), "candidate": str(candidate)},
            "schedule": config["schedule"], "collection": config["collection"],
            "next": "collect fresh inputs; build; validate; prepare candidate; verify VM",
        })
        if files(source) != before["build_source"] or files(candidate) != before["old_candidate"]:
            raise ValueError("Source changed during snapshot")
        root.rename(destination)
    return destination


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args()
    print(prepare(args.source, args.candidate, args.out, args.days))
