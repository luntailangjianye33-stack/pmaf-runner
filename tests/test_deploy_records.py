import copy
import importlib.util
import io
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
import tempfile
import unittest

from pmaf.configuration import read_json
from pmaf.scheduler import RunnerLock, Scheduler


def load_script(name):
    path = Path(__file__).resolve().parents[1] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


records = load_script("check_deploy_records")
prepare = load_script("prepare_deploy_smoke").prepare


class DeploymentRecords(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = prepare(Path(temp.name) / "experiment")

    def complete(self):
        account = read_json(next((self.root / "qb/accounts").glob("*/account.json")))
        scheduler = Scheduler(self.root)
        try:
            scheduler.plan()
            scheduler.resume()
            scheduler.tick(account["time"]["presentation_utc"])
        finally:
            scheduler.close()

    def test_restart_preserves_records_and_detects_extra_attempt_file(self):
        self.complete()
        before = records.snapshot(self.root)
        self.complete()
        after = records.snapshot(self.root)
        records.compare(after, before)
        self.assertEqual(len(after["attempts"]), 12)
        baseline = self.root.parent / "baseline.json"
        result = self.root.parent / "after.json"
        with redirect_stdout(io.StringIO()):
            records.main(["--experiment", str(self.root), "--out", str(baseline)])
            records.main([
                "--experiment", str(self.root), "--out", str(result),
                "--baseline", str(baseline),
            ])
        self.assertEqual(read_json(result)["comparison"], "unchanged")
        self.assertFalse(read_json(result)["new_boot_verified"])
        extra = self.root / "submissions/unexpected.txt"
        extra.write_text("unexpected")
        with self.assertRaises(ValueError):
            records.snapshot(self.root)

    def test_incomplete_run_cannot_be_baseline(self):
        with self.assertRaisesRegex(ValueError, "12 accepted"):
            records.snapshot(self.root)

    def test_running_scheduler_blocks_inspection(self):
        with RunnerLock(self.root), self.assertRaisesRegex(RuntimeError, "Another scheduler"):
            records.snapshot(self.root)

    def test_changed_contents_and_same_boot_are_rejected(self):
        self.complete()
        before = records.snapshot(self.root)
        after = copy.deepcopy(before)
        after["files"]["qb/manifest.json"] = "changed"
        with self.assertRaisesRegex(ValueError, "files"):
            records.compare(after, before)
        with self.assertRaisesRegex(ValueError, "boot ID"):
            records.compare(before, before, require_new_boot=True)
        after = copy.deepcopy(before)
        before["boot_id"], after["boot_id"] = "boot-one", "boot-two"
        records.compare(after, before, require_new_boot=True)

    def test_evidence_cannot_be_overwritten(self):
        output = self.root.parent / "baseline.json"
        output.write_text("preserve")
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            records.main(["--experiment", str(self.root), "--out", str(output)])
        self.assertEqual(output.read_text(), "preserve")
