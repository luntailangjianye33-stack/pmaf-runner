"""Extract Eurostat releases and retain target-level resolution evidence outside QB."""

import re
from decimal import Decimal
from .sources import inspect_html, decimal_value

MONTHS = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
]


def extract(path, kind, geo, period):
    doc = inspect_html(path)
    if "Euro indicators - Eurostat" not in doc.title:
        raise ValueError("not an official release content page")
    if geo not in ("EA21", "EU27_2020"):
        raise ValueError("unsupported geography")
    label = "Euro area" if geo == "EA21" else "EU"
    y, m = period.split("-")
    short = MONTHS[int(m) - 1] + "-" + y[2:]
    space = short.replace("-", " ")
    matches = []
    for ti, t in enumerate(doc.tables):
        if not t or not t[0]:
            continue
        title = t[0][0]
        if kind == "sts_monthly":
            if not ("% change compared with" in title and "previous month" in title):
                continue
            if short not in t[1]:
                continue
            col = t[1].index(short)
            for ri, r in enumerate(t):
                if r and r[0] == label and len(r) > col and r[col]:
                    matches.append((ti, ri, col, decimal_value(r[col]), title, r[col]))
        elif kind == "unemployment":
            if title != "Seasonally adjusted unemployment, totals":
                continue
            if short not in t[2][:5]:
                continue
            col = t[2][:5].index(short) + 1
            for ri, r in enumerate(t):
                if r and r[0] == label:
                    matches.append((ti, ri, col, decimal_value(r[col]), title, r[col]))
        elif kind == "hicp_flash":
            if title != "Euro area annual inflation and its components (%)":
                continue
            if geo != "EA21" or t[2][-2:] != [space, space]:
                raise ValueError("flash period/region mismatch")
            for ri, r in enumerate(t):
                if r and r[0] == "All-items HICP":
                    col = len(r) - 2
                    raw = r[col]
                    if not raw.endswith("e"):
                        raise ValueError("flash estimate flag missing")
                    matches.append((ti, ri, col, decimal_value(raw[:-1]), title, raw))
        elif kind == "trade":
            required = label + " trade - non seasonally adjusted data (bn €)"
            if title != required or space not in t[1]:
                continue
            col = t[1].index(space)
            rowlabel = (
                "Extra-EA trade balance" if geo == "EA21" else "Extra-EU trade balance"
            )
            for ri, r in enumerate(t):
                if r and r[0] == rowlabel:
                    matches.append((ti, ri, col, decimal_value(r[col]), title, r[col]))
        else:
            raise ValueError("unknown resolution kind")
    if len(matches) != 1:
        raise ValueError("expected one exact target cell, got " + str(len(matches)))
    ti, ri, ci, v, title, raw = matches[0]
    return {
        "value": float(v),
        "table_index": ti,
        "row_index": ri,
        "column_index": ci,
        "table_title": title,
        "raw_cell": raw,
        "reference_month": period,
        "geo": geo,
    }


# Resolution records are separate from construction-time extraction fixtures.
import argparse
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo
from pathlib import Path

from .accounts import digest, inside, json_bytes, load_account, _inventory
from .configuration import loads, read_json, utc_time, validate_record
from .collect import fetch
from .store import immutable, IntegrityError


def now_utc():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def accounts_for_experiment(experiment):
    root = Path(experiment).resolve()
    runtime = validate_record("runtime", read_json(root / "protocol/runtime.json"))
    qb = inside(root, runtime["qb_path"])
    _, entries = _inventory(qb, runtime["qb_manifest_sha256"])
    qids = sorted(
        Path(name).parent.name
        for name in entries
        if name.startswith("accounts/") and name.endswith("/account.json")
    )
    return runtime, [
        load_account(qb, qid, expected_manifest_sha256=runtime["qb_manifest_sha256"])[
            "account"
        ]
        for qid in qids
    ]


def target_accounts(experiment, target_id):
    if not re.fullmatch(r"[A-Za-z0-9_.-]+", target_id) or target_id in (".", ".."):
        raise ValueError("Invalid release target ID")
    runtime, accounts = accounts_for_experiment(experiment)
    selected = [a for a in accounts if a["release_target_id"] == target_id]
    if not selected:
        raise ValueError("Target absent from pinned QB")
    first = selected[0]
    for a in selected:
        for key in (
            "dataset",
            "series_key",
            "reference_month",
            "unit",
            "time",
            "bank_id",
        ):
            if a[key] != first[key]:
                raise IntegrityError("Formats disagree on target: " + key)
        for key in ("kind", "unit", "vintage"):
            if a["resolution"][key] != first["resolution"][key]:
                raise IntegrityError("Formats disagree on resolution rule")
    return runtime, selected


class ReleasePage(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ld = None
        self.articles = []
        self.text = []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.hidden += 1
        if tag == "script" and dict(attrs).get("type") == "application/ld+json":
            self.ld = []

    def handle_data(self, text):
        if self.ld is not None:
            self.ld.append(text)
        if not self.hidden:
            self.text.append(text)

    def handle_endtag(self, tag):
        if tag == "script" and self.ld is not None:
            try:
                item = loads("".join(self.ld))
                if isinstance(item, dict) and item.get("@type") == "NewsArticle":
                    self.articles.append(item)
            except ValueError:
                pass
            self.ld = None
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)


def official_url(url):
    parts = urlsplit(url)
    if (
        parts.scheme != "https"
        or parts.netloc != "ec.europa.eu"
        or parts.query
        or parts.fragment
        or not re.fullmatch(
            r"/eurostat/web/products-euro-indicators/w/[0-9]-[0-9]{8}-(?:ap|bp)",
            parts.path,
        )
    ):
        raise ValueError("Expected an exact Eurostat euro-indicator release URL")
    return parts.path.rsplit("/", 1)[-1]


TABLE_PREFIX = {
    "sts_inpr_m": "Industrial production % change",
    "sts_inppd_m": "Industrial producer prices on the domestic market % change",
    "sts_trtu_m": "Volume of retail trade % change",
    "sts_sepr_m": "Services production % change",
    "sts_copr_m": "Production in construction % change",
}


def inspect_release(path, account, url):
    """Fail closed if the page does not identify the requested first/flash value.

    datePublished is publisher-declared time, NOT a measured availability time.
    Changed pages require review; a latest API value is never substituted.
    """
    code = official_url(url)
    page = ReleasePage()
    page.feed(Path(path).read_text(encoding="utf-8"))
    if len(page.articles) != 1:
        raise ValueError("missing_or_ambiguous_article_metadata")
    article = page.articles[0]
    if not all(
        isinstance(article.get(k), str)
        for k in ("datePublished", "dateModified", "headline")
    ):
        raise ValueError("invalid_article_metadata_types")
    published = utc_time(article["datePublished"])
    modified = utc_time(article["dateModified"])
    if modified != published:
        raise ValueError("modified_release_requires_review")
    entity_record = article.get("mainEntityOfPage")
    if not isinstance(entity_record, dict) or not isinstance(
        entity_record.get("@id"), str
    ):
        raise ValueError("invalid_article_identity")
    entity = entity_record["@id"]
    # AP/BP may differ after a publisher redirect, but release date/family must match.
    if code[:10].lower() not in entity.lower():
        raise ValueError("article_identity_mismatch")
    if (
        published.astimezone(ZoneInfo("Europe/Luxembourg")).strftime("%d%m%Y")
        != code.split("-")[1]
    ):
        raise ValueError("article_date_mismatch")
    body = re.sub(r"\s+", " ", " ".join(page.text))
    geo = account["series_key"]["geo"]
    if geo == "EA21" and not re.search(r"EA\s*21", body):
        raise ValueError("EA21_definition_missing")
    if geo == "EU27_2020" and not re.search(r"EU\s*27", body):
        raise ValueError("EU27_definition_missing")
    kind = account["resolution"]["kind"]
    result = extract(Path(path), kind, geo, account["reference_month"])
    table = inspect_html(Path(path)).tables[result["table_index"]]
    dataset = account["dataset"]
    if kind == "sts_monthly":
        if not result["table_title"].startswith(TABLE_PREFIX.get(dataset, "\0")):
            raise ValueError("wrong_indicator_table")
        header = table[1]
        if account["unit"] != "percent":
            raise ValueError("unit_mismatch")
    elif kind == "unemployment":
        header = table[2][:5]
        if (
            dataset != "une_rt_m"
            or account["unit"] != "percent"
            or table[1][1] != "Rates (%)"
        ):
            raise ValueError("unemployment_series_or_unit_mismatch")
    elif kind == "hicp_flash":
        header = table[2]
        if (
            dataset != "prc_hicp_minr"
            or account["unit"] != "percent"
            or account["resolution"]["vintage"] != "flash_first_release"
            or "flash estimate" not in body.lower()
        ):
            raise ValueError("flash_vintage_or_unit_mismatch")
    elif kind == "trade":
        header = table[1]
        expected = "ext_st_easitc" if geo == "EA21" else "ext_st_eu27_2020sitc"
        if dataset != expected or account["unit"] != "billion EUR":
            raise ValueError("trade_series_or_unit_mismatch")
    else:
        raise ValueError("unsupported_resolution_kind")
    if kind != "hicp_flash" and account["resolution"]["vintage"] != "first_release":
        raise ValueError("unsupported_vintage")
    months = []
    for cell in header:
        match = re.fullmatch(r"([A-Z][a-z]{2})[- ]([0-9]{2})", cell)
        if match and match[1] in MONTHS:
            months.append(f"20{match[2]}-{MONTHS.index(match[1])+1:02d}")
    if not months or max(months) != account["reference_month"]:
        raise ValueError("target_is_not_latest_month_in_release")
    if account["resolution"]["unit"] != account["unit"]:
        raise ValueError("resolution_unit_mismatch")
    result.update(
        unit=account["unit"],
        vintage=account["resolution"]["vintage"],
        dataset=dataset,
        publisher_declared_publication_utc=article["datePublished"],
        publisher_declared_modified_utc=article["dateModified"],
        publication_time_basis="NewsArticle.datePublished; not independently observed",
        page_headline=article["headline"],
    )
    return result


def outcome_folder(root, target_id):
    path = inside(root, "outcomes/" + target_id)
    if path != Path(root).resolve() / "outcomes" / target_id:
        raise IntegrityError("Linked outcome directory")
    return path


def resolve_target(
    experiment,
    target_id,
    source_url,
    *,
    attempt_id,
    archived_source=None,
    archived_provenance=None,
    clock=now_utc,
):
    """Fetch after scheduled release, or replay an archived source in simulation.

    An attempt is immutable. Retry a failed acquisition under a NEW attempt ID.
    The first resolved attempt is shared by both forecast formats.
    """
    root = Path(experiment).resolve()
    runtime, group = target_accounts(root, target_id)
    account = group[0]
    official_url(source_url)
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", attempt_id):
        raise ValueError("Invalid attempt ID")
    mode = (
        "historical_simulation"
        if archived_source is not None
        else "official_acquisition"
    )
    if (archived_source is None) != (archived_provenance is None):
        raise ValueError("Archive replay requires original provenance")
    folder = outcome_folder(root, target_id)
    if (folder / "outcome.json").exists():
        result = load_outcome(root, target_id)
        if result["source_url"] != source_url:
            raise IntegrityError("Resolved source cannot be replaced")
        return result
    attempt = folder / "attempts" / attempt_id
    if (attempt / "resolution.json").exists():
        saved = read_json(attempt / "resolution.json")
        if saved["source_url"] != source_url or saved["mode"] != mode:
            raise IntegrityError("Attempt identity changed")
        _verify_resolution(root, runtime, account, saved)
        if saved["status"] == "resolved":
            immutable(folder / "outcome.json", json_bytes(saved))
        return saved
    started = clock()
    if utc_time(started) < utc_time(account["time"]["scheduled_release_utc"]):
        raise ValueError("Acquisition is before the scheduled release")
    attempt.mkdir(parents=True, exist_ok=True)
    source = attempt / "release.html"
    provenance = attempt / "release.html.provenance.json"
    # An incomplete attempt must be inspected, not fetched over.
    if source.exists() or provenance.exists() or (attempt / "start.json").exists():
        raise IntegrityError(
            "Interrupted outcome attempt; retain and use a new attempt ID"
        )
    immutable(
        attempt / "start.json",
        json_bytes({"started_at_utc": started, "mode": mode, "source_url": source_url}),
    )
    if archived_source is not None:
        raw = Path(archived_source).read_bytes()
        meta = read_json(Path(archived_provenance))
        if (
            digest(raw) != meta["sha256"]
            or len(raw) != meta["bytes"]
            or meta["url"] != source_url
        ):
            raise IntegrityError("Historical source/provenance mismatch")
        immutable(source, raw)
        immutable(provenance, json_bytes(meta))
    else:
        fetch(attempt, {"path": "release.html", "url": source_url})
    acquired = clock() if source.exists() and provenance.exists() else None
    record = {
        "schema_version": "0.5.0",
        "mode": mode,
        "attempt_id": attempt_id,
        "experiment_id": runtime["experiment_id"],
        "bank_id": account["bank_id"],
        "qb_manifest_sha256": runtime["qb_manifest_sha256"],
        "release_target_id": target_id,
        "reference_month": account["reference_month"],
        "geo": account["series_key"]["geo"],
        "dataset": account["dataset"],
        "status": "unresolved",
        "value": None,
        "unit": account["unit"],
        "vintage": account["resolution"]["vintage"],
        "scheduled_release_utc": account["time"]["scheduled_release_utc"],
        "observed_publication_utc": None,
        "publisher_declared_publication_utc": None,
        "acquired_at_utc": acquired,
        "resolved_at_utc": clock(),
        "source_url": source_url,
        "source_path": None,
        "source_sha256": None,
        "provenance_sha256": None,
        "extraction_location": None,
        "extraction": None,
        "reason": "source_acquisition_failed",
    }
    if acquired is not None:
        raw, meta = source.read_bytes(), read_json(provenance)
        record.update(
            source_path=source.relative_to(root).as_posix(),
            source_sha256=digest(raw),
            provenance_sha256=digest(provenance.read_bytes()),
        )
        try:
            if digest(raw) != meta["sha256"] or len(raw) != meta["bytes"]:
                raise ValueError("source_provenance_mismatch")
            official_url(meta["final_url"])
            if meta["status"] != 200:
                raise ValueError("source_http_error")
            result = inspect_release(source, account, meta["final_url"])
            if utc_time(result["publisher_declared_publication_utc"]) > utc_time(
                acquired
            ):
                raise ValueError("publication_after_acquisition")
            record.update(
                status="resolved",
                value=result["value"],
                extraction=result,
                publisher_declared_publication_utc=result[
                    "publisher_declared_publication_utc"
                ],
                extraction_location=f"table {result['table_index']}; row {result['row_index']}; column {result['column_index']} (zero-based)",
                reason=None,
            )
        except (ValueError, KeyError, IndexError) as error:
            record["reason"] = "release_validation_failed: " + str(error)
    record["resolved_at_utc"] = clock()
    validate_record("outcome", record)
    immutable(attempt / "resolution.json", json_bytes(record))
    if record["status"] == "resolved":
        immutable(folder / "outcome.json", json_bytes(record))
    return record


def _verify_resolution(root, runtime, account, record):
    validate_record("outcome", record)
    expected = {
        "experiment_id": runtime["experiment_id"],
        "bank_id": account["bank_id"],
        "qb_manifest_sha256": runtime["qb_manifest_sha256"],
        "release_target_id": account["release_target_id"],
        "reference_month": account["reference_month"],
        "unit": account["unit"],
        "vintage": account["resolution"]["vintage"],
        "dataset": account["dataset"],
        "geo": account["series_key"]["geo"],
        "scheduled_release_utc": account["time"]["scheduled_release_utc"],
    }
    if any(record[k] != v for k, v in expected.items()):
        raise IntegrityError("Outcome belongs to another target or QB")
    if record["schema_version"] != "0.5.0":
        raise IntegrityError("Only archive-backed 0.5.0 outcomes can be scored")
    if record["source_path"] is not None:
        source = inside(root, record["source_path"])
        base = (
            outcome_folder(root, account["release_target_id"])
            / "attempts"
            / record["attempt_id"]
        )
        if source != base / "release.html":
            raise IntegrityError("Unexpected outcome source path")
        prov = source.with_name(source.name + ".provenance.json")
        if (
            digest(source.read_bytes()) != record["source_sha256"]
            or digest(prov.read_bytes()) != record["provenance_sha256"]
        ):
            raise IntegrityError("Outcome evidence changed")
        meta = read_json(prov)
        if (
            meta["sha256"] != record["source_sha256"]
            or meta["url"] != record["source_url"]
        ):
            raise IntegrityError("Outcome provenance disagrees with source")
        if record["status"] == "resolved":
            if meta["status"] != 200:
                raise IntegrityError("Resolved outcome has an HTTP failure")
            extraction = inspect_release(source, account, meta["final_url"])
            if (
                extraction != record["extraction"]
                or record["value"] != extraction["value"]
                or record["publisher_declared_publication_utc"]
                != extraction["publisher_declared_publication_utc"]
            ):
                raise IntegrityError("Outcome disagrees with archived source")
    if record["acquired_at_utc"] is not None and utc_time(
        record["acquired_at_utc"]
    ) > utc_time(record["resolved_at_utc"]):
        raise IntegrityError("Resolution precedes acquisition")


def load_outcome(experiment, target_id):
    root = Path(experiment).resolve()
    runtime, group = target_accounts(root, target_id)
    folder = outcome_folder(root, target_id)
    marker = folder / "outcome.json"
    if marker.exists():
        record = read_json(marker)
        attempt = folder / "attempts" / record["attempt_id"] / "resolution.json"
        if marker.read_bytes() != attempt.read_bytes():
            raise IntegrityError("Outcome selection differs from retained attempt")
    else:
        attempts = [read_json(p) for p in folder.glob("attempts/*/resolution.json")]
        if not attempts:
            return None
        if any(r["status"] == "resolved" for r in attempts):
            raise IntegrityError(
                "Resolved attempt lacks selection marker; resume its attempt"
            )
        record = max(attempts, key=lambda r: utc_time(r["resolved_at_utc"]))
    _verify_resolution(root, runtime, group[0], record)
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, type=Path)
    parser.add_argument("--release-target-id", required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--attempt-id", required=True)
    args = parser.parse_args()
    print(
        json_bytes(
            resolve_target(
                args.experiment,
                args.release_target_id,
                args.source_url,
                attempt_id=args.attempt_id,
            )
        ).decode("utf8")
    )


if __name__ == "__main__":
    main()
