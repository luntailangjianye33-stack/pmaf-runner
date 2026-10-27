"""Save simulation responses for all accounts, then reconcile and check QB bytes."""

import argparse
from collections import Counter
from datetime import timedelta
from pathlib import Path
import shutil
from unittest.mock import patch

from pmaf import __version__
from pmaf.accounts import digest, json_bytes
from pmaf.build import manifest
from pmaf.configuration import read_json, loads, utc_time
from pmaf.store import Store


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    source, out = args.source.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    for directory in ("qb", "protocol"):
        shutil.copytree(source / directory, out / directory)
    # Keep the QB and its construction-code inventory unchanged. Only the new
    # experiment identity changes; this is not a new bank construction.
    config = loads(
        "\n".join(
            line
            for line in (out / "protocol/experiment_config.yaml")
            .read_text(encoding="utf-8-sig")
            .splitlines()
            if not line.lstrip().startswith("#")
        )
    )
    config["experiment_id"] = out.name
    (out / "protocol/experiment_config.yaml").write_bytes(json_bytes(config))
    runtime = read_json(out / "protocol/runtime.json")
    runtime["experiment_id"] = out.name
    (out / "protocol/runtime.json").write_bytes(json_bytes(runtime))
    before = manifest(source / "qb")
    store = Store(out, simulation=True)
    summaries = []
    try:
        with patch("socket.socket", side_effect=AssertionError("network forbidden")):
            for index, path in enumerate(
                sorted((out / "qb/accounts").glob("*/account.json"))
            ):
                run = store.register(path.parent.name, "openai-sol")
                req = store.request(run)
                times = loads(req["payload"]["messages"][1]["content"])["schedule"]
                t, c = times["presentation_utc"], times["submission_deadline_utc"]
                late = (
                    (utc_time(c) + timedelta(seconds=1))
                    .isoformat()
                    .replace("+00:00", "Z")
                )
                if index % 5 == 4:
                    store.mark_missing(run, late)
                else:
                    attempt = store.start_attempt(run, t)
                    if index % 5 == 3:
                        store.finish_attempt(
                            run,
                            attempt,
                            status="uncertain",
                            error="SIMULATION: delivery unknown",
                        )
                    else:
                        text = (
                            '{"value":0.5}'
                            if index % 5 != 1
                            else '{"value":"not numeric"}'
                        )
                        received = (
                            late
                            if index % 5 == 2
                            else (utc_time(t) + timedelta(seconds=10))
                            .isoformat()
                            .replace("+00:00", "Z")
                        )
                        store.finish_attempt(
                            run,
                            attempt,
                            received_at_utc=received,
                            raw_response=json_bytes(
                                {"simulation": True, "answer_text": text}
                            ),
                            answer_text=text,
                            provider_request_id=f"simulation-{index:03d}",
                            usage={"input_tokens": None, "output_tokens": None},
                            cost_jpy=0,
                        )
                summaries.append(store.summary(run))
        reconciliation = store.reconcile(workers_stopped=True)
        assert not reconciliation["unindexed_files"]
        assert before == manifest(out / "qb") == manifest(source / "qb")
        counts = dict(Counter(s["status"] for s in summaries))
        assert counts == {
            "accepted": 6,
            "invalid": 12,
            "uncertain": 6,
            "missing": 6,
        }, counts
        (out / "quality").mkdir()
        (out / "quality/runs.json").write_bytes(json_bytes(summaries))
        result = {
            "status": "PASS",
            "software_version": __version__,
            "mode": "simulation",
            "accounts": len(summaries),
            "statuses": counts,
            "reconciliation": reconciliation,
            "source_qb_files": len(before),
            "qb_unchanged": True,
            "qb_manifest_sha256": digest((out / "qb/manifest.json").read_bytes()),
            "api_calls": 0,
            "actual_forecasts": 0,
            "linux_tested": False,
        }
        (out / "quality/step2_summary.json").write_bytes(json_bytes(result))
        (out / "README.md").write_text(
            "# STEP 2 保存処理の試験\n\n全回答・時刻は保存処理を試すための模擬記録。実際の予測ではない。API通信は行っていない。\n"
            f"QBはSTEP 1の保存版を変更せずコピーした。コード一覧はQB構築時の0.2.0を指す。保存処理は{__version__}。\n"
            "quality/step2_summary.jsonが検査結果。submissions/に原文と判定、runtime/jobs.sqliteに台帳がある。\n",
            encoding="utf-8",
        )
        print(json_bytes(result).decode("utf-8"))
    finally:
        store.close()


if __name__ == "__main__":
    main()
