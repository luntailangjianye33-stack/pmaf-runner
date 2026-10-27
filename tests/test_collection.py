import io
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

from pmaf.collect import fetch
from pmaf.configuration import read_json


class Collection(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.spec = {"path": "raw.json", "url": "https://example.org/public"}

    def response(self):
        response = MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"test": 1}'
        response.status = 200
        response.headers = {"Content-Type": "application/json"}
        response.url = self.spec["url"]
        return response

    def test_cache_verified_without_refetch_and_url_change_rejected(self):
        with patch("urllib.request.urlopen", return_value=self.response()) as open_url:
            self.assertEqual(fetch(self.root, self.spec)["status"], 200)
            self.assertTrue(fetch(self.root, self.spec)["cached"])
            self.assertEqual(open_url.call_count, 1)
            with self.assertRaises(ValueError):
                fetch(self.root, {**self.spec, "url": "https://example.org/other"})

    def test_partial_pair_preserved(self):
        (self.root / "raw.json").write_bytes(b"existing")
        with patch(
            "urllib.request.urlopen", side_effect=AssertionError("must not fetch")
        ):
            with self.assertRaisesRegex(ValueError, "Incomplete"):
                fetch(self.root, self.spec)
        self.assertEqual((self.root / "raw.json").read_bytes(), b"existing")

    def test_network_failure_persisted_without_fake_response(self):
        with patch("urllib.request.urlopen", side_effect=TimeoutError("timeout")):
            self.assertEqual(fetch(self.root, self.spec)["status"], "ERROR")
        record = read_json(next(self.root.glob("*.error.json")))
        self.assertEqual(record["error_type"], "TimeoutError")
        self.assertFalse((self.root / "raw.json").exists())
        self.assertFalse((self.root / "raw.json.provenance.json").exists())

    def test_interruption_between_pair_renames_detected(self):
        real_replace = os.replace

        def interrupted(src, dst):
            if str(dst).endswith("provenance.json"):
                raise OSError("simulated interruption")
            real_replace(src, dst)

        with (
            patch("urllib.request.urlopen", return_value=self.response()),
            patch("pmaf.collect.os.replace", side_effect=interrupted),
        ):
            self.assertEqual(fetch(self.root, self.spec)["status"], "ERROR")
        self.assertTrue((self.root / "raw.json").exists())
        self.assertTrue(list(self.root.glob("*.pending")))
        with self.assertRaisesRegex(ValueError, "Incomplete"):
            fetch(self.root, self.spec)

    def test_active_or_stale_lock_prevents_second_writer(self):
        (self.root / "raw.json.collect.lock").write_text("lock")
        with self.assertRaisesRegex(ValueError, "active or interrupted"):
            fetch(self.root, self.spec)

    def test_http_failure_body_and_status_preserved(self):
        error = urllib.error.HTTPError(
            self.spec["url"], 404, "missing", {}, io.BytesIO(b"missing")
        )
        with patch("urllib.request.urlopen", side_effect=error):
            self.assertEqual(fetch(self.root, self.spec)["status"], 404)
        self.assertEqual((self.root / "raw.json").read_bytes(), b"missing")
        self.assertEqual(
            read_json(self.root / "raw.json.provenance.json")["status"], 404
        )

    def test_deep_outcome_path_can_archive_both_files(self):
        root = self.root
        while len(str(root)) < 202:
            size = min(60, 202 - len(str(root)) - 1)
            if size <= 0:
                break
            root = root / ("a" * size)
        with patch("urllib.request.urlopen", return_value=self.response()):
            self.assertEqual(fetch(root, self.spec)["status"], 200)
        self.assertEqual((root / "raw.json").read_bytes(), b'{"test": 1}')
        self.assertEqual(read_json(root / "raw.json.provenance.json")["status"], 200)
