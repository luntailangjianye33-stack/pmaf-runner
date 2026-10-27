"""Offline integration: all accounts, six slots, then failure cases. No paid APIs."""

import argparse
from collections import Counter
from pathlib import Path
import shutil
from unittest.mock import patch

from pmaf import __version__
from pmaf.accounts import json_bytes
from pmaf.build import manifest
from pmaf.configuration import loads, read_json
from pmaf.providers.mock import SCENARIOS
from pmaf.run import run_mock
from pmaf.store import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    source, out = args.source.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    for directory in ("qb", "protocol", "inputs"):
        shutil.copytree(source / directory, out / directory)
    config_path = out / "protocol/experiment_config.yaml"
    config = loads(
        "\n".join(
            line
            for line in config_path.read_text(encoding="utf-8-sig").splitlines()
            if not line.lstrip().startswith("#")
        )
    )
    config["experiment_id"] = out.name
    config_path.write_bytes(json_bytes(config))
    runtime = read_json(out / "protocol/runtime.json")
    runtime["experiment_id"] = out.name
    (out / "protocol/runtime.json").write_bytes(json_bytes(runtime))
    qids = sorted(p.parent.name for p in (out / "qb/accounts").glob("*/account.json"))
    models = read_json(out / "protocol/models.lock.json")["models"]
    before = manifest(source / "qb")
    normal, failures = [], []
    with patch("socket.socket", side_effect=AssertionError("Network prohibited")):
        for qid in qids:
            for model in models:
                result = run_mock(out, qid, model["config_id"])
                assert result["status"] == "accepted"
                normal.append(result)
        expected = {
            "normal": "accepted",
            "invalid": "invalid",
            "not_sent": "transport_error",
            "lost": "uncertain",
            "partial": "uncertain",
            "http_error": "invalid",
            "incomplete": "invalid",
        }
        for index, scenario in enumerate(SCENARIOS):
            result = run_mock(
                out, qids[index], models[0]["config_id"], 2, scenario=scenario
            )
            assert result["status"] == expected[scenario]
            failures.append({"scenario": scenario, **result})
    store = Store(out, simulation=True)
    try:
        reconciliation = store.reconcile(workers_stopped=True)
        assert not reconciliation["unindexed_files"]
        assert store.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert store.db.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        store.close()
    assert before == manifest(source / "qb") == manifest(out / "qb")
    assert (source / "qb/manifest.json").read_bytes() == (
        out / "qb/manifest.json"
    ).read_bytes()
    quality = out / "quality"
    quality.mkdir()
    (quality / "runs.json").write_bytes(json_bytes(normal + failures))
    summary = {
        "status": "PASS",
        "software_version": __version__,
        "mode": "simulation",
        "accounts": len(qids),
        "model_slots": len(models),
        "normal_runs": len(normal),
        "failure_scenario_runs": len(failures),
        "statuses": dict(Counter(r["status"] for r in normal + failures)),
        "qb_unchanged": True,
        "qb_files_including_manifest": len(before) + 1,
        "api_calls": 0,
        "actual_forecasts": 0,
        "cost_jpy": 0,
        "linux_tested": False,
        "live_model_connections_tested": False,
        "reconciliation": reconciliation,
    }
    (quality / "step3_summary.json").write_bytes(json_bytes(summary))
    (out / "README.md").write_text(
        "# STEP 3 接続処理の模擬試験\n\n30口座×6枠×1反復と7つの追加シナリオ。値0.5・時刻・利用量は模擬データであり、モデルの予測成績ではない。API送信0回。\nQBとモデル候補の保存版は変更していない。実在モデルへの接続確認は未実施。\n",
        encoding="utf-8",
    )
    print(json_bytes(summary).decode("utf-8"))


if __name__ == "__main__":
    main()
