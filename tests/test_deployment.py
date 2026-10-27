import io
import base64
import json
import signal
import threading
import tempfile
import unittest
from pathlib import Path
from contextlib import redirect_stdout
from unittest.mock import Mock, MagicMock, patch

import test_store as storage_tests
from pmaf.accounts import json_bytes
from pmaf.cli import main as cli
from pmaf.scheduler import Scheduler, default_settings
from pmaf.secrets import SecretAccessError, SecretManagerKeys, main as secret_cli


class Secrets(unittest.TestCase):
    resource = "projects/example-project/secrets/model-api/versions/1"

    def source(self):
        return SecretManagerKeys({"OpenAI": self.resource})

    def response(self, client, raw=b"test-key", crc=123, name=None, status=200):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = status
        response.iter_content.return_value = [
            json.dumps(
                {
                    "name": name or self.resource,
                    "payload": {
                        "data": base64.b64encode(raw).decode(),
                        "dataCrc32c": str(crc),
                    },
                }
            ).encode()
        ]
        client.get.return_value = response
        return response

    def test_reference_only_and_pinned_version(self):
        for name in (
            "sk-example-key",
            self.resource.replace("/1", "/latest"),
            self.resource + "?x=1",
        ):
            with self.assertRaises(ValueError):
                SecretManagerKeys({"OpenAI": name})
        with self.assertRaises(ValueError):
            SecretManagerKeys({"unknown": self.resource})

    def test_checked_key_only_returned_in_memory(self):
        client = Mock()
        self.response(client)
        source = self.source()
        output = io.StringIO()
        with (
            patch("pmaf.secrets._sdk", return_value=(client, lambda b: 123)),
            redirect_stdout(output),
        ):
            self.assertEqual(source.get("OpenAI"), "test-key")
        self.assertEqual(output.getvalue(), "")
        self.assertNotIn("test-key", repr(source.__dict__))
        client.get.assert_called_once_with(
            "https://secretmanager.googleapis.com/v1/" + self.resource + ":access",
            timeout=20,
            max_allowed_time=30,
            allow_redirects=False,
            stream=True,
        )

    def test_corruption_and_wrong_resource_fail_closed(self):
        for name, crc in ((self.resource, 124), (self.resource[:-1] + "2", 123)):
            client = Mock()
            self.response(client, crc=crc, name=name)
            with patch("pmaf.secrets._sdk", return_value=(client, lambda b: 123)):
                with self.assertRaises(SecretAccessError):
                    self.source().get("OpenAI")

    def test_remote_error_is_redacted(self):
        client = Mock()
        client.get.side_effect = RuntimeError("private-token-DO-NOT-LOG")
        with patch("pmaf.secrets._sdk", return_value=(client, lambda b: 123)):
            with self.assertRaises(SecretAccessError) as error:
                self.source().get("OpenAI")
        self.assertNotIn("private-token", str(error.exception))
        self.assertTrue(error.exception.__suppress_context__)

    def test_invalid_key_is_not_returned(self):
        for value in (b"", b"key\n", b"key\x00", b"\xff", b"x" * 8193):
            client = Mock()
            self.response(client, raw=value)
            with patch("pmaf.secrets._sdk", return_value=(client, lambda b: 123)):
                with self.assertRaises(SecretAccessError):
                    self.source().get("OpenAI")

    def test_network_requires_explicit_check_flag(self):
        with patch("pmaf.secrets._sdk") as sdk, redirect_stdout(io.StringIO()):
            with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):
                secret_cli(["check", "--config", "unused.json"])
        sdk.assert_not_called()

    def test_http_errors_and_oversized_response(self):
        client = Mock()
        response = self.response(client, status=403)
        with patch("pmaf.secrets._sdk", return_value=(client, lambda b: 123)):
            with self.assertRaises(SecretAccessError):
                self.source().get("OpenAI")
            response.status_code = 200
            response.iter_content.return_value = [b"x" * 65537]
            with self.assertRaises(SecretAccessError):
                self.source().get("OpenAI")

    def test_actual_sdk_payload_and_crc_offline(self):
        try:
            from google.auth.transport.requests import AuthorizedSession
            import google_crc32c
            import requests
        except ImportError:
            self.skipTest("Optional Google Cloud dependencies not installed")
        value = b"offline-test-key"
        response = requests.Response()
        response.status_code = 200
        response._content = json.dumps(
            {
                "name": self.resource,
                "payload": {
                    "data": base64.b64encode(value).decode(),
                    "dataCrc32c": str(google_crc32c.value(value)),
                },
            }
        ).encode()
        response._content_consumed = True
        with (
            patch.object(AuthorizedSession, "request", return_value=response),
            patch("socket.socket", side_effect=AssertionError("network forbidden")),
        ):
            self.assertEqual(self.source().get("OpenAI"), value.decode())

    def test_cli_check_never_prints_key_or_remote_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "references.json"
            path.write_text(
                json.dumps(
                    {"schema_version": "0.1.0", "providers": {"OpenAI": self.resource}}
                )
            )
            for failure in (False, True):
                output = io.StringIO()
                with (
                    patch.object(
                        SecretManagerKeys,
                        "get",
                        **(
                            {"side_effect": RuntimeError("private-key")}
                            if failure
                            else {"return_value": "private-key"}
                        ),
                    ),
                    redirect_stdout(output),
                ):
                    code = secret_cli(
                        ["check", "--config", str(path), "--allow-secret-access"]
                    )
                self.assertEqual(code, int(failure))
                self.assertNotIn("private-key", output.getvalue())


class Shutdown(unittest.TestCase):
    setUp = storage_tests.SubmissionStore.setUp

    def prepare(self):
        (self.exp / "protocol/scheduler.json").write_bytes(
            json_bytes(default_settings(self.exp))
        )

    def test_sigterm_persists_stop_and_releases_lock(self):
        self.prepare()
        previous = signal.getsignal(signal.SIGTERM)
        original = Scheduler.tick

        def terminate(scheduler, at=None, **kwargs):
            signal.raise_signal(signal.SIGTERM)
            return original(scheduler, at, **kwargs)

        with patch.object(Scheduler, "tick", terminate), redirect_stdout(io.StringIO()):
            result = cli(["start", "--experiment", str(self.exp)])
            check = cli(["check", "--experiment", str(self.exp)])
        self.assertEqual(signal.getsignal(signal.SIGTERM), previous)
        self.assertEqual(check["sqlite"], "ok")
        with self.assertRaises(ValueError):
            # No live mode can be enabled as a side effect of deployment.
            settings = default_settings(self.exp)
            settings["mode"] = "live"
            (self.exp / "protocol/scheduler.json").write_bytes(json_bytes(settings))
            Scheduler(self.exp)
        self.assertEqual(
            self.store.db.execute(
                "SELECT value FROM scheduler_meta WHERE key='stop'"
            ).fetchone()[0],
            "1",
        )
        self.assertEqual(
            self.store.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 0
        )

    def test_cancelled_tick_does_not_claim_jobs(self):
        self.prepare()
        s = Scheduler(self.exp)
        self.addCleanup(s.close)
        s.plan()
        s.resume()
        stop = threading.Event()
        stop.set()
        s.tick(self.t, stop_event=stop)
        self.assertTrue(s.stopped())
        self.assertEqual(
            self.store.db.execute("SELECT COUNT(*) FROM attempts").fetchone()[0], 0
        )

    def test_shutdown_waits_for_active_worker_without_claiming_more(self):
        settings = default_settings(self.exp)
        settings["max_workers"] = 1
        (self.exp / "protocol/scheduler.json").write_bytes(json_bytes(settings))
        s = Scheduler(self.exp)
        self.addCleanup(s.close)
        s.plan()
        s.resume()
        stop = threading.Event()
        completed = []

        def process(worker, job, clock):
            stop.set()
            worker.finish(job, clock(), "completed")
            completed.append(job["id"])

        with patch.object(Scheduler, "process", process):
            s.tick(self.t, stop_event=stop)
        self.assertEqual(len(completed), 1)
        self.assertTrue(s.stopped())
        self.assertEqual(
            s.db.execute(
                "SELECT state FROM schedule_jobs WHERE id=?", (completed[0],)
            ).fetchone()[0],
            "completed",
        )
