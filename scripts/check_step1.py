"""Offline step-1 acceptance checks. Original inputs/QB are never modified."""

import argparse
import copy
import io
import json
import platform
import shutil
import socket
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from pmaf import __version__
from pmaf.accounts import digest, json_bytes, prepare_preview
from pmaf.build import build, dump, manifest, sha
from pmaf.configuration import load_experiment, read_json, validate_record
from pmaf.reproduce import compare
from pmaf.validate import validate


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    source, out = args.source.resolve(), args.out.resolve()
    if out.exists():
        raise ValueError("Use a new output directory")
    code = Path(__file__).resolve().parents[1]
    original_inventory = {
        p.relative_to(source).as_posix(): sha(p)
        for p in source.rglob("*")
        if p.is_file()
    }
    out.mkdir(parents=True)
    log = io.StringIO()
    suite = unittest.defaultTestLoader.discover(str(code / "tests"))
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    (out / "unit_tests.txt").write_text(log.getvalue(), encoding="utf-8")
    if not result.wasSuccessful():
        raise AssertionError(log.getvalue())
    with patch.object(
        socket, "socket", side_effect=RuntimeError("network prohibited in step 1")
    ):
        # Same historical inputs/settings; only code inventory and its manifest may differ.
        compatibility = out / "compatibility/qb"
        build(source, compatibility)
        diff = compare(source / "qb", compatibility)
        if set(diff["differences"]) != {
            "management/code_inventory.json",
            "manifest.json",
        }:
            raise AssertionError(diff)
        diff["expected_changed_files"] = diff.pop("differences")
        diff["status"] = "PASS"
        diff["scope"] = (
            "164 QB content files identical; code inventory and enclosing manifest intentionally changed"
        )
        dump(out / "compatibility.json", diff)

        experiment = out / "experiment"
        for name in ("inputs", "protocol"):
            shutil.copytree(source / name, experiment / name)
        cfg = load_experiment(experiment / "protocol/experiment_config.yaml")
        cfg["experiment_id"] = "pmaf_step1_20261006"
        cfg["execution"]["paid_execution_enabled"] = False
        (experiment / "protocol/experiment_config.yaml").write_bytes(json_bytes(cfg))
        settings = read_json(experiment / "protocol/build_settings.json")
        settings["bank_id"] = "PMAF_EU_AUTUMN_2026_STEP1_v0.2"
        settings["software_version"] = __version__
        dump(experiment / "protocol/build_settings.json", settings)
        shutil.copyfile(
            code / "config/models.template.json",
            experiment / "protocol/models.lock.json",
        )
        build(experiment, experiment / "qb")
        report = validate(experiment, experiment / "qb", code)
        dump(out / "construction_checks.json", report)
        assert report["construction_integrity"] == "PASS", report["checks_failed"]
        runtime = {
            "schema_version": "0.2.0",
            "experiment_id": cfg["experiment_id"],
            "mode": "preview",
            "paid_execution_enabled": False,
            "qb_path": "qb",
            "qb_manifest_sha256": sha(experiment / "qb/manifest.json"),
            "models_path": "protocol/models.lock.json",
            "models_sha256": sha(experiment / "protocol/models.lock.json"),
            "clock_mode": "account_schedule",
        }
        validate_record("runtime", runtime)
        dump(experiment / "protocol/runtime.json", runtime)
        build(experiment, out / "reproduced/qb")
        reproduction = compare(experiment / "qb", out / "reproduced/qb")
        dump(out / "reproduction.json", reproduction)
        assert reproduction["status"] == "PASS", reproduction

        ids = [
            p.parent.name
            for p in sorted((experiment / "qb/accounts").glob("*/account.json"))
        ]
        models = [
            m["config_id"]
            for m in read_json(experiment / "protocol/models.lock.json")["models"]
        ]
        runs = set()
        for qid in ids:
            reference = None
            for mid in models:
                for rep in (1, 2, 3):
                    request = prepare_preview(experiment, qid, mid, rep)
                    assert json_bytes(request) == json_bytes(
                        prepare_preview(experiment, qid, mid, rep)
                    )
                    if reference is None:
                        reference = request["payload_sha256"]
                        dump(out / "previews" / f"{qid}.json", request)
                    assert request["payload_sha256"] == reference
                    assert request["run_id"] not in runs
                    runs.add(request["run_id"])
        assert len(runs) == 540

        # Exercise a genuinely different schedule in a separate bank.
        changed = out / "changed_schedule"
        shutil.copytree(experiment / "inputs", changed / "inputs")
        shutil.copytree(experiment / "protocol", changed / "protocol")
        alternate = copy.deepcopy(cfg)
        alternate["schedule"].update(
            forecast_lead_hours=120,
            response_window_hours=3,
            primary_scoring_allowance_hours=12,
        )
        (changed / "protocol/experiment_config.yaml").write_bytes(json_bytes(alternate))
        build(changed, changed / "qb")
        changed_report = validate(changed, changed / "qb", code)
        dump(out / "changed_schedule_checks.json", changed_report)
        assert changed_report["construction_integrity"] == "PASS"
        for path in (changed / "qb/accounts").glob("*/account.json"):
            time = read_json(path)["time"]
            assert (time["H_hours"], time["D_hours"], time["b_hours"]) == (120, 3, 12)
        rules = (changed / "qb/global/global_rules.md").read_text(encoding="utf-8")
        assert (
            "公表予定の120時間前、回答期間は3時間、公表後の取得・判定・採点の猶予は12時間"
            in rules
        )

    assert original_inventory == {
        p.relative_to(source).as_posix(): sha(p)
        for p in source.rglob("*")
        if p.is_file()
    }
    summary = {
        "step": 1,
        "local_status": "PASS",
        "software_version": __version__,
        "python": sys.version,
        "platform": platform.platform(),
        "unit_tests": result.testsRun,
        "skipped_tests": len(result.skipped),
        "accounts": len(ids),
        "model_configuration_slots": len(models),
        "preview_identities": len(runs),
        "actual_model_requests": 0,
        "construction_checks_passed": report["checks_passed"],
        "reproduction": reproduction,
        "original_experiment_unchanged": True,
        "alternate_schedule_hours": {"H": 120, "D": 3, "b": 12},
        "linux_installation": "NOT_RUN: no local Linux runtime",
        "formal_freeze": False,
        "next_step": "2: response storage; step 1 Linux installation check remains open",
    }
    dump(out / "summary.json", summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
