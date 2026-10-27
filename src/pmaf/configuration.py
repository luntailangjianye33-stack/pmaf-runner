"""Strict JSON configuration, with compatibility for the original commented JSON file."""

import json
import math
from datetime import datetime, timedelta, timezone
from importlib.resources import files
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker


def _pairs(items):
    result = {}
    for key, value in items:
        if key in result:
            raise ValueError(f"Duplicate JSON key: {key}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Non-finite JSON number: {value}")


def loads(text):
    return json.loads(text, object_pairs_hook=_pairs, parse_constant=_invalid_constant)


def read_json(path):
    return loads(Path(path).read_text(encoding="utf-8-sig"))


def schema(name):
    return loads(
        files("pmaf_schemas")
        .joinpath(name + ".schema.json")
        .read_text(encoding="utf-8")
    )


def validate_record(name, record):
    checker = FormatChecker()

    @checker.checks("date-time", raises=(ValueError, TypeError))
    def check_utc(value):
        if not isinstance(value, str):
            return True
        utc_time(value)
        return True

    Draft202012Validator(schema(name), format_checker=checker).validate(record)
    # JSON Schema's number type does not itself exclude Python NaN/Infinity.
    json.dumps(record, allow_nan=False)
    return record


def utc_time(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() != timedelta(0):
        raise ValueError(f"Expected an explicitly UTC timestamp: {value}")
    return result.astimezone(timezone.utc)


def load_experiment(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    # The historical .yaml file is JSON preceded by one comment, not general YAML.
    if text.startswith("#"):
        text = text.partition("\n")[2]
    config = loads(text)
    schedule = config["schedule"]
    h, d, b = (
        schedule[key]
        for key in (
            "forecast_lead_hours",
            "response_window_hours",
            "primary_scoring_allowance_hours",
        )
    )
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in (h, d, b)):
        raise ValueError("H, D and b must be finite numbers")
    if not 0 < d < h or b <= 0:
        raise ValueError("Require 0 < D < H and b > 0")
    if utc_time(schedule["operating_start_utc"]) >= utc_time(
        schedule["operating_end_utc"]
    ):
        raise ValueError("Operating interval must have positive length")
    if (
        config["collection"]["release_date_start_inclusive"]
        > config["collection"]["release_date_end_inclusive"]
    ):
        raise ValueError("Release date interval is reversed")
    info = config["information"]
    supported = {
        "history_observations": 24,
        "standard_deviation_ddof": 1,
        "prompt_language": "en",
        "web_search": False,
        "external_tools": False,
        "cross_model_discussion": False,
    }
    for key, expected in supported.items():
        if info.get(key) != expected:
            raise ValueError(f"Unsupported configuration in this implementation: {key}")
    return config
