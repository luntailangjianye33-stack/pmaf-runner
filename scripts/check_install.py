"""Verify the installed wheel in a clean environment and save installation evidence."""

import argparse
import importlib.metadata
import io
import json
import platform
import subprocess
import sys
import unittest
from pathlib import Path
from jsonschema import Draft202012Validator
import pmaf
from pmaf.configuration import schema

parser = argparse.ArgumentParser()
parser.add_argument("--out", type=Path, required=True)
args = parser.parse_args()
args.out.mkdir(parents=True, exist_ok=True)
code = Path(__file__).resolve().parents[1]
installed = Path(pmaf.__file__).resolve()
assert not installed.is_relative_to(
    code
), "Expected a wheel installation, not the source tree"
for name in (
    "account",
    "runtime",
    "models",
    "request",
    "response",
    "outcome",
    "submission",
    "exchange",
):
    Draft202012Validator.check_schema(schema(name))
log = io.StringIO()
result = unittest.TextTestRunner(stream=log, verbosity=2).run(
    unittest.defaultTestLoader.discover(str(code / "tests"))
)
(args.out / "unit_tests_wheel.txt").write_text(log.getvalue(), encoding="utf-8")
check = subprocess.run(
    [sys.executable, "-m", "pip", "check"], capture_output=True, text=True
)
record = {
    "status": "PASS" if result.wasSuccessful() and check.returncode == 0 else "FAIL",
    "platform": platform.platform(),
    "python": sys.version,
    "installed_module": str(installed),
    "tests": result.testsRun,
    "skipped": len(result.skipped),
    "pip_check": check.stdout.strip(),
    "packages": {
        d.metadata["Name"]: d.version for d in importlib.metadata.distributions()
    },
    "linux_tested": platform.system() == "Linux",
}
(args.out / "environment.lock.json").write_text(
    json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
)
print(json.dumps(record, ensure_ascii=False, indent=2))
raise SystemExit(record["status"] != "PASS")
