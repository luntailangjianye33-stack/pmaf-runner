import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from pmaf.credentials import PrivateFileKeys, VARIABLES, from_config, main
from pmaf.providers.http import HttpTransport
from pmaf.providers.protocol import build_request
from pmaf.secrets import SecretAccessError, SecretManagerKeys


class Credentials(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "keys.private.env"
        self.path.write_text("\n".join(f'{v}="test-{i}"' for i, v in enumerate(VARIABLES.values())), encoding="utf-8")
        self.config = Path(self.temp.name) / "source.json"
        self.config.write_text(json.dumps({"kind": "private_env", "path": str(self.path)}), encoding="utf-8")

    def test_all_providers_and_safe_status(self):
        keys = from_config(self.config)
        for i, provider in enumerate(VARIABLES):
            self.assertEqual(keys.get(provider), f"test-{i}")
        output = io.StringIO()
        with contextlib.redirect_stdout(output), patch("socket.socket", side_effect=AssertionError("offline")):
            self.assertEqual(main(["--config", str(self.config)]), 0)
        self.assertNotIn("test-", output.getvalue())
        self.assertFalse(json.loads(output.getvalue())["model_api_called"])

    def test_missing_duplicate_malformed_and_placeholder_fail_safely(self):
        for text in ('OPENAI_API_KEY=', 'OPENAI_API_KEY=one\nOPENAI_API_KEY=two',
                     'OPENAI_API_KEY="private-secret', 'OPENAI_API_KEY=YOUR_API_KEY',
                     'OPENAI_API_KEY=private secret', 'unexpected-private-secret'):
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(SecretAccessError) as caught:
                    PrivateFileKeys(self.path).get("OpenAI")
                self.assertEqual(str(caught.exception), "credential_file_missing_or_invalid")
        self.path.write_text('OPENAI_API_KEY=one', encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--config", str(self.config)]), 1)

    def test_disabled_transport_does_not_access_secrets(self):
        source = Mock()
        wire = build_request("OpenAI", "test-model", [{"role": "system", "content": "test"}, {"role": "user", "content": "test"}], 16, {})
        with self.assertRaises(ValueError):
            HttpTransport(key_source=source).send(wire, timeout=1)
        source.get.assert_not_called()

    def test_file_credentials_reach_correct_auth_headers_without_network(self):
        for i, provider in enumerate(VARIABLES):
            with self.subTest(provider=provider), patch("pmaf.providers.http.http.client.HTTPSConnection") as connection:
                reply = connection.return_value.getresponse.return_value
                reply.status, reply.length = 200, 0
                reply.read1.return_value = b""
                wire = build_request(provider, "test-model", [{"role": "system", "content": "test"}, {"role": "user", "content": "test"}], 16, {})
                HttpTransport(enable_paid_calls=True, key_source=from_config(self.config)).send(wire, timeout=1)
                headers = connection.return_value.request.call_args.kwargs["headers"]
                name = "x-api-key" if provider == "Anthropic" else "x-goog-api-key" if provider == "Google" else "Authorization"
                self.assertEqual(headers[name], ("Bearer " if name == "Authorization" else "") + f"test-{i}")
                self.assertNotIn(f"test-{i}", connection.return_value.request.call_args.kwargs["body"].decode())

    def test_secret_manager_configuration_and_explicit_access(self):
        reference = Path(self.temp.name) / "secrets.json"
        reference.write_text(json.dumps({"schema_version": "0.1.0", "providers": {p: "projects/test-project/secrets/key/versions/1" for p in VARIABLES}}), encoding="utf-8")
        self.config.write_text(json.dumps({"kind": "secret_manager", "path": str(reference)}), encoding="utf-8")
        self.assertIsInstance(from_config(self.config), SecretManagerKeys)
        with patch.object(SecretManagerKeys, "get", return_value="hidden-value") as get, contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(main(["--config", str(self.config)]), 1)
            get.assert_not_called()
            self.assertEqual(main(["--config", str(self.config), "--allow-secret-access"]), 0)
            self.assertEqual(get.call_count, 5)

    def test_failed_key_source_does_not_send_or_expose_exception(self):
        source = Mock()
        source.get.side_effect = RuntimeError("private-key-value")
        wire = build_request("OpenAI", "test-model", [{"role": "system", "content": "test"}, {"role": "user", "content": "test"}], 16, {})
        with patch("pmaf.providers.http.http.client.HTTPSConnection") as connection:
            with self.assertRaises(SecretAccessError) as caught:
                HttpTransport(enable_paid_calls=True, key_source=source).send(wire, timeout=1)
            self.assertEqual(str(caught.exception), "credential_access_failed")
            self.assertTrue(caught.exception.__suppress_context__)
            connection.assert_not_called()
