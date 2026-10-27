"""Fresh, archived pre-presentation evidence. Unknown is never permission to send."""

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
import uuid
import math
import re

from .accounts import digest, inside, json_bytes
from .collect import fetch
from .configuration import read_json, utc_time
from .sources import history_stride
from .store import immutable


def assess_sources(account, events, data, now):
    """Check an exact calendar event and the specified series in a JSON-stat snapshot.

    Absence means only 'not found in the checked API', not proof of global absence.
    All-day calendar entries cannot establish an exact release time and are held.
    """
    matches = [
        e
        for e in events
        if str(e.get("recordid")) == str(account["calendar_package_id"])
    ]
    if len(matches) != 1:
        return "calendar_event_missing_or_ambiguous"
    event = matches[0]
    if event.get("preliminary") is not False or event.get("allDay") is not False:
        return "exact_release_time_unverified"
    if utc_time(event["start"]) != utc_time(account["time"]["scheduled_release_utc"]):
        return "release_schedule_changed"
    if utc_time(event["start"]) <= utc_time(now):
        return "release_not_in_future"
    if account["dataset"] not in event.get("datasetCodes", "").split(","):
        return "calendar_dataset_mismatch"
    month = utc_time(account["reference_month"] + "-01T00:00:00Z")
    # Calendar period labels are English; never depend on the host locale.
    months = (
        "January",
        "February",
        "March",
        "April",
        "May",
        "June",
        "July",
        "August",
        "September",
        "October",
        "November",
        "December",
    )
    expected_period = f"{months[month.month - 1]} {month.year}"
    if event.get("period") != expected_period:
        return "calendar_reference_period_mismatch"
    if data.get("class") != "dataset" or data.get("version") != "2.0":
        return "unknown_statistics_format"
    if set(data["id"]) != set(account["series_key"]) | {"time"}:
        return "statistics_dimensions_mismatch"
    if (
        len(data["id"]) != len(data["size"])
        or len(set(data["id"])) != len(data["id"])
        or any(type(n) is not int or n < 1 for n in data["size"])
    ):
        return "statistics_dimensions_empty"
    for key, size in zip(data["id"], data["size"]):
        indices = data["dimension"][key]["category"]["index"]
        if not isinstance(indices, dict) or sorted(indices.values()) != list(
            range(size)
        ):
            return "statistics_indices_invalid"
    if not isinstance(data.get("value"), dict):
        return "unsupported_statistics_values"
    for key, value in account["series_key"].items():
        if value not in data["dimension"][key]["category"]["index"]:
            return "statistics_series_missing"
    rows = history_stride(data, account["series_key"])
    if not rows:
        return "statistics_history_empty"
    if any(
        not re.fullmatch(r"\d{4}-\d{2}", r["period"])
        or type(r["value"]) not in (int, float)
        or not math.isfinite(r["value"])
        for r in rows
    ):
        return "invalid_statistics_history"
    if any(r["period"] >= account["reference_month"] for r in rows):
        return "target_or_later_value_already_available"
    return None


def official_source(url, path):
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or u.netloc != "ec.europa.eu"
        or not u.path.startswith(path)
        or u.fragment
    ):
        raise ValueError("Unapproved preflight source")


def check(experiment, account, spec, now):
    root = Path(experiment).resolve()
    folder = root / "runtime/preflight" / uuid.uuid4().hex
    folder.mkdir(parents=True)
    record = {
        "mode": "simulation",
        "target_id": account["release_target_id"],
        "checked_at_utc": now,
        "status": "held",
        "reason": "preflight_not_configured",
        "evidence": [],
        "scope": "checked_sources_only",
    }
    if spec["kind"] == "fixture":
        path = inside(root, spec["path"])
        raw = path.read_bytes()
        if digest(raw) != spec["sha256"]:
            raise ValueError("Preflight fixture changed")
        fixture = read_json(path)
        if fixture.get("mode") != "simulation":
            raise ValueError("Fixture must be explicitly synthetic")
        immutable(folder / "fixture.json", raw)
        record["evidence"].append(
            {
                "path": str((folder / "fixture.json").relative_to(root)),
                "sha256": digest(raw),
            }
        )
        reason = (
            None
            if fixture.get("calendar") == "unchanged"
            and fixture.get("publication") == "not_found"
            else "synthetic_preflight_failed"
        )
        record.update(
            reason=reason,
            status="clear" if reason is None else "held",
            scope="synthetic_fixture",
        )
    elif spec["kind"] == "official":
        record["checked_at_utc"] = datetime.now(timezone.utc).isoformat()
        try:
            official_source(spec["calendar_url"], "/eurostat/o/calendars/eventsJson")
            official_source(
                spec["statistics_url"],
                "/eurostat/api/dissemination/statistics/1.0/data/",
            )
            if (
                urlsplit(spec["statistics_url"]).path.rsplit("/", 1)[-1]
                != account["dataset"]
            ):
                raise ValueError("Statistics URL identifies another dataset")
            values = []
            for name, url in (
                ("calendar", spec["calendar_url"]),
                ("statistics", spec["statistics_url"]),
            ):
                fetch(folder, {"path": name + ".json", "url": url})
                path = folder / (name + ".json")
                meta = read_json(folder / (name + ".json.provenance.json"))
                official_source(meta["final_url"], "/eurostat/")
                if urlsplit(meta["final_url"]).path != urlsplit(url).path:
                    raise ValueError("Preflight source redirected to another resource")
                if meta["status"] != 200 or digest(path.read_bytes()) != meta["sha256"]:
                    raise ValueError("Invalid source acquisition")
                values.append(read_json(path))
                record["evidence"].append(
                    {
                        "path": path.relative_to(root).as_posix(),
                        "sha256": meta["sha256"],
                    }
                )
            reason = assess_sources(account, *values, record["checked_at_utc"])
            record.update(reason=reason, status="clear" if reason is None else "held")
        except (
            ValueError,
            KeyError,
            IndexError,
            TypeError,
            AttributeError,
            OverflowError,
            OSError,
        ):
            record.update(reason="official_preflight_unverifiable", status="held")
    elif spec["kind"] != "unconfigured":
        raise ValueError("Unknown preflight kind")
    immutable(folder / "check.json", json_bytes(record))
    return record, (folder / "check.json").relative_to(root).as_posix()
