"""Read verified accounts and produce offline model-input previews. Never dispatches APIs."""

import argparse
import hashlib
import json
from datetime import timedelta
from pathlib import Path, PurePosixPath

from .configuration import load_experiment, loads, read_json, utc_time, validate_record


def digest(data):
    return hashlib.sha256(data).hexdigest()


def json_bytes(value):
    return (
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        + "\n"
    ).encode("utf-8")


def inside(root, relative):
    """Resolve references, including ../../global, without leaving the QB."""
    root = Path(root).resolve()
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise ValueError(f"Path leaves its permitted root: {relative}")
    return path


def _inventory(qb, expected_manifest_sha256):
    raw = inside(qb, "manifest.json").read_bytes()
    if digest(raw) != expected_manifest_sha256:
        raise ValueError(
            "QB manifest does not match the version pinned in runtime settings"
        )
    manifest = loads(raw.decode("utf-8"))
    entries = {}
    for entry in manifest["files"]:
        name = entry["path"]
        pure = PurePosixPath(name)
        if (
            pure.is_absolute()
            or ".." in pure.parts
            or "\\" in name
            or ":" in name
            or pure.as_posix() != name
        ):
            raise ValueError(f"Invalid inventory path: {name}")
        if name in entries:
            raise ValueError(f"Duplicate inventory path: {name}")
        entries[name] = entry
    return manifest, entries


def load_account(qb, question_id, *, expected_manifest_sha256):
    qb = Path(qb).resolve()
    if (
        not question_id
        or any(c in question_id for c in "/\\:")
        or question_id in (".", "..")
    ):
        raise ValueError("Question ID must be a single directory name")
    manifest, entries = _inventory(qb, expected_manifest_sha256)
    verified = {}

    def checked(path):
        resolved = path.resolve()
        if not resolved.is_relative_to(qb):
            raise ValueError("Account reference leaves QB")
        name = resolved.relative_to(qb).as_posix()
        if name not in entries:
            raise ValueError(f"Reference is not in pinned QB inventory: {name}")
        raw = resolved.read_bytes()
        record = entries[name]
        if len(raw) != record["bytes"] or digest(raw) != record["sha256"]:
            raise ValueError(f"Saved QB file changed: {name}")
        verified[name] = record["sha256"]
        return raw.decode("utf-8")

    folder = inside(qb, "accounts/" + question_id)
    account = loads(checked(folder / "account.json"))
    validate_record("account", account)
    if (
        account["question_id"] != question_id
        or account["bank_id"] != manifest["bank_id"]
    ):
        raise ValueError("Account identity does not match QB/directory")
    # Explicit file contract; a modified account cannot nominate management/fixtures as materials.
    if account["materials"] != ["materials.md", "data/history.csv"]:
        raise ValueError("Unsupported material list")
    if (
        account["local_rules"] != "local_rules.md"
        or account["global_rules"] != "../../global/global_rules.md"
    ):
        raise ValueError("Unsupported rule reference")
    checked(folder / "question.md")
    materials = [
        {"name": name, "content": checked(folder / name)}
        for name in account["materials"]
    ]
    individual = checked(folder / account["local_rules"])
    global_text = checked(folder / account["global_rules"])
    heading = "## English rules supplied to forecasters"
    if global_text.count(heading) != 1:
        raise ValueError("Missing or ambiguous English global rules section")
    english = global_text.split(heading, 1)[1].strip()
    if not english or "\n#" in english:
        raise ValueError("Unexpected content after English rules")
    t = account["time"]
    T, C, R, B = [
        utc_time(t[key])
        for key in (
            "presentation_utc",
            "submission_deadline_utc",
            "scheduled_release_utc",
            "resolution_deadline_utc",
        )
    ]
    if not T < C < R < B or (R - T, C - T, B - R) != tuple(
        timedelta(hours=t[k]) for k in ("H_hours", "D_hours", "b_hours")
    ):
        raise ValueError("Account time constraints are inconsistent")
    contract = account["response_contract"]
    user = {
        "question": account["question_en"],
        "materials": materials,
        "individual_rules": individual,
        "response_contract": {
            k: contract[k]
            for k in (
                "field",
                "type",
                "unit",
                "minimum",
                "maximum",
                "target_functional",
            )
        },
        "schedule": {
            k: t[k]
            for k in (
                "presentation_utc",
                "submission_deadline_utc",
                "scheduled_release_utc",
            )
        },
    }
    payload = {
        "messages": [
            {"role": "system", "content": english},
            {"role": "user", "content": json_bytes(user).decode("utf-8").rstrip("\n")},
        ]
    }
    return {
        "account": account,
        "payload": payload,
        "sources": verified,
        "manifest_sha256": expected_manifest_sha256,
    }


def prepare_preview(experiment, question_id, model_config_id, repetition=1):
    """Return an envelope. Only envelope['payload'] is intended for a future adapter."""
    experiment = Path(experiment).resolve()
    runtime = validate_record(
        "runtime", read_json(experiment / "protocol/runtime.json")
    )
    config = load_experiment(experiment / "protocol/experiment_config.yaml")
    model_path = inside(experiment, runtime["models_path"])
    if digest(model_path.read_bytes()) != runtime["models_sha256"]:
        raise ValueError("Model settings differ from pinned version")
    models = validate_record("models", read_json(model_path))
    ids = [m["config_id"] for m in models["models"]]
    if len(set(ids)) != len(ids) or model_config_id not in ids:
        raise ValueError("Missing or duplicate model configuration ID")
    if (
        type(repetition) is not int
        or not 1
        <= repetition
        <= config["question_counts"]["repetitions_per_model_question"]
    ):
        raise ValueError("Repetition outside configured range")
    loaded = load_account(
        inside(experiment, runtime["qb_path"]),
        question_id,
        expected_manifest_sha256=runtime["qb_manifest_sha256"],
    )
    account = loaded["account"]
    schedule = config["schedule"]
    for account_key, config_key in (
        ("H_hours", "forecast_lead_hours"),
        ("D_hours", "response_window_hours"),
        ("b_hours", "primary_scoring_allowance_hours"),
    ):
        if account["time"][account_key] != schedule[config_key]:
            raise ValueError("Runtime schedule disagrees with stored account")
    if (
        not utc_time(schedule["operating_start_utc"])
        <= utc_time(account["time"]["presentation_utc"])
        < utc_time(account["time"]["resolution_deadline_utc"])
        <= utc_time(schedule["operating_end_utc"])
    ):
        raise ValueError("Account lies outside operating interval")
    if runtime["experiment_id"] != config["experiment_id"]:
        raise ValueError("Experiment identifiers disagree")
    identity = {
        "experiment_id": runtime["experiment_id"],
        "bank_id": account["bank_id"],
        "qb_manifest_sha256": loaded["manifest_sha256"],
        "question_id": question_id,
        "model_config_id": model_config_id,
        "models_sha256": runtime["models_sha256"],
        "repetition": repetition,
    }
    return validate_record(
        "request",
        {
            "schema_version": "0.2.0",
            **identity,
            "run_id": digest(json_bytes(identity)),
            "mode": "preview",
            "dispatch_allowed": False,
            "payload": loaded["payload"],
            "payload_sha256": digest(json_bytes(loaded["payload"])),
            "source_files": loaded["sources"],
        },
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", type=Path, required=True)
    parser.add_argument("--question-id", required=True)
    parser.add_argument("--model-config-id", required=True)
    parser.add_argument("--repetition", type=int, default=1)
    args = parser.parse_args()
    print(
        json_bytes(
            prepare_preview(
                args.experiment, args.question_id, args.model_config_id, args.repetition
            )
        ).decode("utf-8"),
        end="",
    )


if __name__ == "__main__":
    main()
