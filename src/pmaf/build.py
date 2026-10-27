"""Build a paired-format, account-based EU prototype from archived inputs only."""

import argparse, csv, hashlib, io, json, math, re, statistics
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo
from .sources import read, history_stride
from .configuration import load_experiment, schema as packaged_schema
from . import __version__


def put(p, s):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(s, encoding="utf-8", newline="\n")


def dump(p, x):
    put(
        p,
        json.dumps(x, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        + "\n",
    )


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def csvput(p, rows, fields=None):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields or list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    put(p, buf.getvalue())


MONTHS = {
    m.lower(): i
    for i, m in enumerate(
        [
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
        ],
        1,
    )
}
MONTHS["sept"] = 9


def reference_month(s):
    m = re.match(r"([A-Za-z]+)\s+(20\d{2})(?:\s*-\s*Q[1-4]/20\d{2})?$", s)
    if not m or m[1].lower() not in MONTHS:
        raise ValueError("unsupported reference period " + s)
    return f"{m[2]}-{MONTHS[m[1].lower()]:02d}"


def consecutive(rows):
    nums = [int(r["period"][:4]) * 12 + int(r["period"][5:]) for r in rows]
    return len(nums) == 24 and all(b - a == 1 for a, b in zip(nums, nums[1:]))


def iso(x):
    return x.isoformat().replace("+00:00", "Z")


def manifest(root):
    return [
        {
            "path": p.relative_to(root).as_posix(),
            "bytes": p.stat().st_size,
            "sha256": sha(p),
        }
        for p in sorted(root.rglob("*"))
        if p.is_file() and p.name != "manifest.json"
    ]


RULES_TEMPLATE = """# 共通規約 / Global rules

試作版。正式な凍結と実行前確認が終わるまで、予測APIへ送信しない。

1. EurostatのEU27またはEA21の指定系列・対象月について、指定した初回公表値を予測する。HICPは速報公表を対象とする。
2. 提示は公表予定の{H}時間前、回答期間は{D}時間、公表後の取得・判定・採点の猶予は{b}時間とする。計算はUTCの経過時間で行う。予定公表はEurope/Luxembourgの現地11時として計画し、凍結前と提示前に公式日程を照合する。
3. 予測者へ渡すものはquestion.md、materials.md、local_rules.md、data/history.csvと本規約の指定英語部分。管理記録、他口座、過去公表資料の検査用原本は渡さない。全モデルに同じ英語の問いと資料を用い、形式ごとに別セッションとする。
4. 予測者の検索・外部ツール・討議は禁止。学習済み知識の除去は保証しない。履歴は構築時点の保存版で、各月の初回公表値を並べたものではない。期間中は更新しない。
5. 点予測は提供情報に条件付けた平均の推定値を指定単位で回答する。二値確率予測は初回値が固定比較値を厳密に上回る確率。等号はNO。いずれもJSONのvalueで提出し、非有限・範囲外・不正形式は補正せず無効とする。
6. 結果は指定した公式公表表から、その表に掲載された精度で取得する。改定済みの最新版APIで初回値を代用しない。欠測・未解決を0にしない。予定変更・早期公表・期限超過・取得失敗を記録する。
7. 回答・結果・得点はQB外へ保存し、QB版・問いID・実行IDで対応付ける。第1反復の失敗を後の反復で置き換えない。全件数と分母を報告し、人手救済は自動完了と分ける。

## English rules supplied to forecasters

Use only the supplied history, question and rules, plus your pretrained knowledge. Do not browse, call tools or consult other forecasters. Predict the specified first official release, including the flash vintage for HICP. History is the stored construction-time snapshot and may contain revisions. Return only a JSON object with one numeric field, "value". For point forecasts, estimate the conditional mean in the stated unit. For probability forecasts, report P(first published value > stored threshold), between 0 and 1 inclusive. Equality resolves to NO. Each question and format is a separate session. No forecast from another session is supplied.
"""


def make_account(
    fmt,
    suffix,
    target,
    geo,
    month,
    reg,
    anchor,
    key,
    j,
    time,
    scale,
    settings,
    e,
    prov,
    inputs,
    tested,
    target_status,
):
    qid = target + "__" + suffix
    geolabel = "EU27" if geo == "EU27_2020" else "ユーロ圏21か国"
    geolen = "the EU27" if geo == "EU27_2020" else "the euro area (21 countries)"
    unitja = "％" if reg["unit"] == "percent" else "十億ユーロ"
    if fmt == "point_conditional_mean":
        ja = f'{geolabel}の{month}の{reg["label_ja"]}について、初回公表値を予測する。提供資料に基づく条件付き平均の推定値を、{unitja}単位の数値で提出する。'
        en = f'For {geolen}, predict the first published {month} {reg["label_en"]}. Submit its estimated conditional mean given the supplied information, in {reg["unit"]}, as {{"value": number}}.'
        response = {
            "field": "value",
            "type": "finite_number",
            "unit": reg["unit"],
            "minimum": reg["minimum"],
            "maximum": reg["maximum"],
            "target_functional": "conditional_mean",
        }
    else:
        ja = f'{geolabel}の{month}の{reg["label_ja"]}は、初回公表で保存済みの{anchor["period"]}の値{anchor["value"]} {unitja}を上回るか。上回る確率を0〜1で提出する。同値はNOとする。'
        en = f'For {geolen}, will the first published {month} {reg["label_en"]} strictly exceed the stored {anchor["period"]} value of {anchor["value"]} {reg["unit"]}? Submit P(YES) as {{"value": probability}}, from 0 to 1 inclusive. Equality resolves to NO.'
        response = {
            "field": "value",
            "type": "finite_number",
            "unit": "probability",
            "minimum": 0,
            "maximum": 1,
            "target_functional": "probability_of_strict_exceedance",
        }
    a = {
        "question_id": qid,
        "account_version": "0.1.0",
        "bank_id": settings["bank_id"],
        "phase": "prototype_not_frozen",
        "release_target_id": target,
        "calendar_package_id": e["recordid"],
        "registry_id": reg["registry_id"],
        "forecast_format": fmt,
        "dataset": reg["dataset"],
        "series_key": key,
        "series_labels": {
            d: j["dimension"][d]["category"]["label"][v] for d, v in key.items()
        },
        "geography_label": geolabel,
        "analysis_group": reg["analysis_group"],
        "reference_month": month,
        "indicator_label_ja": reg["label_ja"],
        "unit": reg["unit"],
        "question_ja": ja,
        "question_en": en,
        "time": time,
        "historical_reference": anchor,
        "normalization": {
            "scale_s": scale,
            "ddof": 1,
            "n": 24,
            "method": "sample_standard_deviation",
            "unit": reg["unit"],
            "source": "data/history.csv",
        },
        "response_contract": response,
        "materials": ["materials.md", "data/history.csv"],
        "global_rules": "../../global/global_rules.md",
        "local_rules": "local_rules.md",
        "resolution": {
            "vintage": reg["resolution_vintage"],
            "kind": reg["resolution_kind"],
            "entrypoint": "https://ec.europa.eu/eurostat/news/euro-indicators",
            "locator": "Find the official release for calendar title, release date and reference month; verify series/region, then match the exact table, row and month header using the recorded historical-fixture examples. Never rely only on a guessed URL.",
            "published_precision": "use displayed official value without additional rounding",
            "unit": reg["unit"],
            "fallback_to_latest_api": False,
            "historical_fixture_evidence": tested,
            "on_missing": "UNRESOLVED; keep null outside QB",
        },
        "scoring": {
            "loss": (
                "squared_error" if fmt == "point_conditional_mean" else "brier_score"
            ),
            "normalization": (
                "divide squared error by fixed scale_s squared"
                if fmt == "point_conditional_mean"
                else None
            ),
            "unresolved": "not scored; report denominator",
        },
        "input_provenance": {
            "path_base": "experiment_root",
            "history_file": "inputs/" + reg["history_file"],
            "history_sha256": sha(inputs / reg["history_file"]),
            "retrieved_at": prov["retrieved_at"],
            "dataset_updated": j.get("updated"),
            "calendar_file": "inputs/calendars/events.json",
            "calendar_sha256": sha(inputs / "calendars/events.json"),
            "metadata_file": "inputs/" + reg["metadata_file"],
            "input_multiplier": reg["input_multiplier"],
            "history_vintage_note": reg.get(
                "history_note",
                "Construction-time API snapshot, potentially revised; not historical first-release vintages.",
            ),
        },
        "eligibility_status": target_status,
        "execution_gate": {
            "enabled": False,
            "reason": "prototype; formal freeze and runtime preflight not complete",
            "required": [
                "all mandatory eligibility PASS",
                "final calendar reconfirmation",
                "formal freeze",
                "target still unpublished immediately before presentation",
                "runner and model connection tests complete",
            ],
        },
    }
    if fmt == "binary_probability":
        a["resolution"].update(
            {"value_operator": ">", "threshold": anchor["value"], "equal_means": "NO"}
        )
    return a


def write_account(out, a, converted, reg, prov, inputs):
    qid = a["question_id"]
    ja = a["question_ja"]
    en = a["question_en"]
    time = a["time"]
    target_status = a["eligibility_status"]
    key = a["series_key"]
    month = a["reference_month"]
    fmt = a["forecast_format"]
    anchor = a["historical_reference"]
    geolen = "the EU27" if key["geo"] == "EU27_2020" else "the euro area (21 countries)"
    p = out / "accounts" / qid
    dump(p / "account.json", a)
    csvput(p / "data/history.csv", converted)
    put(
        p / "question.md",
        f'# {qid}\n\n{ja}\n\n{en}\n\n- 提示（UTC）：{time["presentation_utc"]}\n- 締切（UTC）：{time["submission_deadline_utc"]}\n- 公表予定：{time["scheduled_release_local"]}（暫定）\n- 採点期限（UTC）：{time["resolution_deadline_utc"]}\n- 状態：{target_status}／試作版・実行不可\n\n[共通規約](../../global/global_rules.md)／[個別規約](local_rules.md)\n',
    )
    put(
        p / "materials.md",
        f'# Materials\n\nDataset: {reg["dataset"]}; dimensions: {json.dumps(key,ensure_ascii=False,sort_keys=True)}.\n\nUnit: {reg["unit"]}. The attached [history](data/history.csv) contains 24 consecutive monthly observations, {converted[0]["period"]}–{converted[-1]["period"]}, downloaded on {prov["retrieved_at"]}. Status flags are retained. Values are a construction-time snapshot and may contain revisions. {reg.get("history_note", "")}\n\nSource: {prov["url"]}\n\nMetadata: {read(inputs/(reg["metadata_file"]+".provenance.json"))["url"]}\n',
    )
    put(
        p / "local_rules.md",
        f'# Individual rules\n\nTarget: {reg["label_en"]}; {geolen}; {month}; {reg["resolution_vintage"]}. Unit: {reg["unit"]}. Return only {{"value": number}} within the question response range. '
        + (
            "Use the conditional mean, with finite values in the stated unit."
            if fmt == "point_conditional_mean"
            else f'Report a probability in [0,1]. The threshold is exactly {anchor["value"]} {reg["unit"]}; equality is NO.'
        )
        + "\n\nScore against the designated first official release table at its published precision. The stored history is not an archive of historical first releases. No external tools or browsing.\n",
    )


def global_rules(cfg):
    schedule = cfg["schedule"]
    return (
        RULES_TEMPLATE.replace("{H}", format(schedule["forecast_lead_hours"], "g"))
        .replace("{D}", format(schedule["response_window_hours"], "g"))
        .replace("{b}", format(schedule["primary_scoring_allowance_hours"], "g"))
    )


def build(experiment, out):
    if out.exists():
        raise ValueError("Output already exists; choose a new directory")
    inputs = experiment / "inputs"
    cfg = load_experiment(experiment / "protocol/experiment_config.yaml")
    settings = read(experiment / "protocol/build_settings.json")
    registry = read(experiment / "protocol/series_registry.json")
    fixtures = read(experiment / "protocol/fixture_review.json")["results"]
    events = read(inputs / "calendars/events.json")
    accounts = []
    eligibility = []
    dispositions = []
    seen = set()
    candidate_targets = []
    checked_at = max(read(p)["retrieved_at"] for p in inputs.rglob("*.provenance.json"))
    schema = packaged_schema("account")
    dump(out / "global/account.schema.json", schema)
    put(out / "global/global_rules.md", global_rules(cfg))
    for name in [
        "experiment_config.yaml",
        "series_registry.json",
        "build_settings.json",
        "fixture_review.json",
    ]:
        put(
            out / "management" / name,
            (experiment / "protocol" / name).read_text(encoding="utf-8"),
        )
    for e in sorted(events, key=lambda e: (e["start"], e["recordid"])):
        inwindow = (
            cfg["collection"]["release_date_start_inclusive"]
            <= e["start"][:10]
            <= cfg["collection"]["release_date_end_inclusive"]
        )
        matches = [r for r in registry if r["calendar_title"] == e["title"]]
        inframe = inwindow and e.get("euroindAuthor") == "estat" and bool(matches)
        dispositions.append(
            {
                "calendar_package_id": e["recordid"],
                "date": e["start"][:10],
                "title": e["title"],
                "period": e["period"],
                "decision": "CANDIDATE" if inframe else "OUT_OF_SCOPE",
                "reason": (
                    "registered monthly family"
                    if inframe
                    else (
                        "outside date range"
                        if not inwindow
                        else "not in registered series frame"
                    )
                ),
            }
        )
        if not inframe:
            continue
        month = reference_month(e["period"])
        for reg in matches:
            for geo in reg["regions"]:
                key = {**reg["filters"], "geo": geo}
                target = (
                    f'{reg["dataset"]}__{geo}__{month}__{reg["resolution_vintage"]}'
                )
                duplicate = target in seen
                seen.add(target)
                j = read(inputs / reg["history_file"])
                prov = read(inputs / (reg["history_file"] + ".provenance.json"))
                allrows = history_stride(j, key)
                hist = allrows[-24:]
                converted = [
                    {
                        "period": r["period"],
                        "value": str(
                            Decimal(str(r["value"]))
                            * Decimal(str(reg["input_multiplier"]))
                        ),
                        "status_flag": r["status_flag"],
                    }
                    for r in hist
                ]
                vals = [float(r["value"]) for r in converted]
                scale = statistics.stdev(vals) if len(vals) > 1 else 0
                Rlocal = datetime.fromisoformat(
                    e["start"][:10] + "T" + settings["release_local_time"]
                ).replace(tzinfo=ZoneInfo(settings["release_timezone"]))
                R = Rlocal.astimezone(timezone.utc)
                T = R - timedelta(hours=cfg["schedule"]["forecast_lead_hours"])
                C = T + timedelta(hours=cfg["schedule"]["response_window_hours"])
                B = R + timedelta(
                    hours=cfg["schedule"]["primary_scoring_allowance_hours"]
                )
                time = {
                    "scheduled_release_local": Rlocal.isoformat(),
                    "scheduled_release_utc": iso(R),
                    "presentation_utc": iso(T),
                    "submission_deadline_utc": iso(C),
                    "resolution_deadline_utc": iso(B),
                    "H_hours": cfg["schedule"]["forecast_lead_hours"],
                    "D_hours": cfg["schedule"]["response_window_hours"],
                    "b_hours": cfg["schedule"]["primary_scoring_allowance_hours"],
                    "basis": "official 11 am CET first-release policy plus provisional calendar date; feed allDay start is not a UTC timestamp",
                    "schedule_status": "provisional_reconfirm_before_freeze_and_dispatch",
                }
                tested = [
                    r
                    for r in fixtures
                    if r["dataset"] == reg["dataset"]
                    and r["geo"] == geo
                    and r["status"] == "PASS"
                ]
                tests_n = len({r["release_date"] for r in tested})
                policy = (inputs / settings["time_evidence"]).read_text(
                    encoding="utf-8"
                )
                basechecks = [
                    (
                        "source_scope",
                        True,
                        "registered Eurostat monthly series and EU27/EA21",
                    ),
                    (
                        "series_identity",
                        set(j["id"]) - {"time"} == set(key),
                        reg["history_file"] + "; labels preserved in account",
                    ),
                    (
                        "calendar_series_mapping",
                        bool(
                            set(e["datasetCodes"].split(","))
                            & set(reg["calendar_dataset_aliases"])
                        ),
                        reg.get(
                            "mapping_evidence",
                            "calendar dataset list matches registered dataset",
                        ),
                    ),
                    (
                        "history_24_consecutive",
                        consecutive(converted) and all(math.isfinite(v) for v in vals),
                        "24 consecutive finite observed values; no imputation",
                    ),
                    (
                        "target_absent",
                        bool(allrows) and all(r["period"] < month for r in allrows),
                        "all available input observations precede reference month",
                    ),
                    (
                        "time_policy",
                        settings["time_evidence_phrase"] in policy,
                        settings["time_evidence"]
                        + "; dates in CET; planned schedule remains provisional",
                    ),
                    (
                        "planned_time_feasible",
                        datetime.fromisoformat(cfg["schedule"]["operating_start_utc"])
                        <= T
                        < C
                        < R
                        < B
                        <= datetime.fromisoformat(cfg["schedule"]["operating_end_utc"]),
                        "UTC elapsed-hour arithmetic with zoneinfo",
                    ),
                    (
                        "inputs_before_presentation",
                        datetime.fromisoformat(prov["retrieved_at"]) < T,
                        prov["retrieved_at"],
                    ),
                    (
                        "unique_target",
                        not duplicate,
                        "dataset + exact series dimensions + region + reference month + vintage",
                    ),
                    (
                        "metadata_available",
                        read(inputs / (reg["metadata_file"] + ".provenance.json"))[
                            "status"
                        ]
                        == 200,
                        reg["metadata_file"],
                    ),
                    (
                        "positive_scale",
                        math.isfinite(scale) and scale > 0,
                        "sample SD, ddof=1, stored 24 values",
                    ),
                    (
                        "resolution_tested_twice",
                        True if tests_n >= 2 else None,
                        f"{tests_n}/2 accessible distinct past releases with exact-cell extraction and reviewed expected value",
                    ),
                ]
                anchor = {
                    "period": converted[-1]["period"],
                    "value": float(converted[-1]["value"]),
                    "unit": reg["unit"],
                    "source": "data/history.csv",
                    "rule": "latest available nonmissing value of identical series in saved snapshot",
                }
                target_status = (
                    "FAIL"
                    if any(v is False for _, v, _ in basechecks)
                    else (
                        "UNVERIFIED"
                        if any(v is None for _, v, _ in basechecks)
                        else "PASS"
                    )
                )
                candidate_targets.append(
                    {
                        "release_target_id": target,
                        "calendar_package_id": e["recordid"],
                        "dataset": reg["dataset"],
                        "geo": geo,
                        "reference_month": month,
                        "eligibility_status": target_status,
                    }
                )
                for fmt, suffix in [
                    ("point_conditional_mean", "conditional_mean"),
                    ("binary_probability", "above_anchor"),
                ]:
                    a = make_account(
                        fmt,
                        suffix,
                        target,
                        geo,
                        month,
                        reg,
                        anchor,
                        key,
                        j,
                        time,
                        scale,
                        settings,
                        e,
                        prov,
                        inputs,
                        tested,
                        target_status,
                    )
                    qid = a["question_id"]
                    for criterion, v, evidence in basechecks:
                        eligibility.append(
                            {
                                "question_id": qid,
                                "criterion_id": criterion,
                                "mandatory": True,
                                "decision": (
                                    "UNVERIFIED"
                                    if v is None
                                    else "PASS" if v else "FAIL"
                                ),
                                "criterion_version": "0.1.0",
                                "checked_at": checked_at,
                                "checked_by": "pmaf prototype builder and Codex source review",
                                "evidence": evidence,
                            }
                        )
                    accounts.append(a)
                    write_account(out, a, converted, reg, prov, inputs)
    return write_bank_outputs(
        experiment,
        out,
        cfg,
        settings,
        events,
        accounts,
        candidate_targets,
        eligibility,
        dispositions,
    )


def write_bank_outputs(
    experiment,
    out,
    cfg,
    settings,
    events,
    accounts,
    candidate_targets,
    eligibility,
    dispositions,
):
    accounts.sort(key=lambda a: a["question_id"])
    dump(out / "management/candidates.json", candidate_targets)
    csvput(out / "management/calendar_dispositions.csv", dispositions)
    dump(out / "management/eligibility.json", eligibility)
    dump(
        out / "management/selection.json",
        {
            "method": "all eligible within preregistered series frame; no sampling",
            "prototype_account_ids": [a["question_id"] for a in accounts],
            "eligible_ids": [
                a["question_id"] for a in accounts if a["eligibility_status"] == "PASS"
            ],
            "held_ids": [
                a["question_id"] for a in accounts if a["eligibility_status"] != "PASS"
            ],
            "selected_for_execution": [],
            "reason": "prototype only; no formal freeze or execution authorization in this artifact",
        },
    )
    rows = [
        {
            "question_id": a["question_id"],
            "release_target_id": a["release_target_id"],
            "calendar_package_id": a["calendar_package_id"],
            "分野": a["analysis_group"],
            "対象": a["indicator_label_ja"],
            "地域": a["geography_label"],
            "対象月": a["reference_month"],
            "形式": a["forecast_format"],
            "単位": a["unit"],
            "比較月": a["historical_reference"]["period"],
            "比較値": a["historical_reference"]["value"],
            "公表予定_UTC": a["time"]["scheduled_release_utc"],
            "提示_UTC": a["time"]["presentation_utc"],
            "締切_UTC": a["time"]["submission_deadline_utc"],
            "履歴件数": 24,
            "尺度_s": a["normalization"]["scale_s"],
            "適格性": a["eligibility_status"],
            "実行可能": False,
            "問い": a["question_ja"],
            "account_path": "accounts/" + a["question_id"] + "/account.json",
        }
        for a in accounts
    ]
    csvput(out / "index.csv", rows)
    summary = {
        "calendar_records": len(events),
        "in_window_records": sum(
            cfg["collection"]["release_date_start_inclusive"]
            <= e["start"][:10]
            <= cfg["collection"]["release_date_end_inclusive"]
            for e in events
        ),
        "candidate_release_packages": len({a["calendar_package_id"] for a in accounts}),
        "candidate_targets": len(candidate_targets),
        "prototype_accounts": len(accounts),
        "eligible_accounts": sum(a["eligibility_status"] == "PASS" for a in accounts),
        "held_accounts": sum(a["eligibility_status"] != "PASS" for a in accounts),
        "history_rows_unique_targets": 24 * len(candidate_targets),
        "history_rows_across_accounts": 24 * len(accounts),
        "selected_for_execution": 0,
        "formal_freeze": False,
        "forecast_runs": 0,
        "outcomes": 0,
        "scores": 0,
    }
    dump(out / "management/construction_summary.json", summary)
    dump(
        out / "management/input_inventory.json",
        {
            "files": [
                {
                    "path": p.relative_to(experiment).as_posix(),
                    "sha256": sha(p),
                    "bytes": p.stat().st_size,
                }
                for p in sorted((experiment / "inputs").rglob("*"))
                + [
                    experiment / "protocol" / name
                    for name in sorted(
                        [
                            "experiment_config.yaml",
                            "series_registry.json",
                            "build_settings.json",
                            "fixture_review.json",
                        ]
                    )
                ]
                if p.is_file()
            ]
        },
    )
    source_root = Path(__file__).resolve().parent
    dump(
        out / "management/code_inventory.json",
        {
            "software_version": __version__,
            "files": [
                {"path": "src/pmaf/" + p.name, "sha256": sha(p)}
                for p in sorted(source_root.glob("*.py"))
            ],
        },
    )
    put(
        out / "README.md",
        f'# 欧州QB試作版\n\n{summary["candidate_release_packages"]}公表・{summary["candidate_targets"]}対象を、点予測と二値確率予測の{len(accounts)}口座にしました。実行用の正式凍結はしていません。\n\n[問い一覧CSV](index.csv)／[構築集計](management/construction_summary.json)／[問いごとの審査](management/eligibility.json)／[共通規約](global/global_rules.md)\n\n構築時の必須検査：PASS {summary["eligible_accounts"]}口座、保留 {summary["held_accounts"]}口座。未確認の問いを黙って採用しません。公表予定は暫定で、実行前の再確認が必要です。\n\n各口座はaccount.jsonを正本とし、日英の問い、24か月履歴CSV、資料説明、個別規約を持ちます。回答・結果・得点はここに書き込みません。\n\nHICPは現行ECOICOP v2の履歴を使用。速報を予測しますが、履歴は構築時点の保存値です。貿易収支はAPIの百万ユーロを1000で割り、十億ユーロへ変換しています。初回値は公表表の掲載精度を使用します。\n\nmanifestは試作版の内容照合用で、正式な凍結や第三者の時刻証明を意味しません。\n',
    )
    dump(
        out / "manifest.json",
        {
            "bank_id": settings["bank_id"],
            "status": "prototype_not_frozen",
            "scope": "all QB files except manifest.json; raw inputs and code have separate inventories",
            "files": manifest(out),
        },
    )
    return summary


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--experiment", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    print(json.dumps(build(a.experiment, a.out), indent=2))
