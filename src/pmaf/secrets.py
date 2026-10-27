"""Read version-pinned API keys into memory; never persist or print their values."""

import argparse
import base64
import json
import re
from pathlib import Path

from .configuration import read_json

PROVIDERS = frozenset(("OpenAI", "Anthropic", "Google", "DeepSeek", "Alibaba Cloud"))
RESOURCE = re.compile(
    r"projects/(?:[a-z][a-z0-9-]{4,61}[a-z0-9]|[0-9]+)/secrets/"
    r"[A-Za-z0-9_-]{1,255}/versions/[1-9][0-9]*"
)


class SecretAccessError(RuntimeError):
    """Safe diagnostic without SDK response bodies or credentials."""


def _sdk():
    # Optional deployment dependencies; offline/core installations need no SDK.
    from google.auth.compute_engine import Credentials
    from google.auth.transport.requests import AuthorizedSession
    import google_crc32c

    # Use only the VM's attached identity; do not load service-account key files.
    credentials = Credentials(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    return (
        AuthorizedSession(credentials, refresh_timeout=20, max_refresh_attempts=0),
        google_crc32c.value,
    )


class SecretManagerKeys:
    def __init__(self, references):
        if not isinstance(references, dict) or not references:
            raise ValueError("Expected provider-to-secret-version references")
        if not set(references).issubset(PROVIDERS):
            raise ValueError("Unsupported secret provider")
        if any(
            not isinstance(v, str) or not RESOURCE.fullmatch(v)
            for v in references.values()
        ):
            raise ValueError(
                "Use a Secret Manager resource with an explicit numeric version"
            )
        self.references = dict(references)

    @classmethod
    def from_file(cls, path):
        config = read_json(path)
        if (
            set(config) != {"schema_version", "providers"}
            or config["schema_version"] != "0.1.0"
        ):
            raise ValueError("Unsupported secret reference configuration")
        return cls(config["providers"])

    def get(self, provider):
        if provider not in self.references:
            raise ValueError("No configured secret for provider")
        name = self.references[provider]
        client = None
        try:
            client, crc32c = _sdk()
            with client.get(
                "https://secretmanager.googleapis.com/v1/" + name + ":access",
                timeout=20,
                max_allowed_time=30,
                allow_redirects=False,
                stream=True,
            ) as response:
                if response.status_code != 200:
                    raise SecretAccessError("secret_http_error")
                chunks, size = [], 0
                for chunk in response.iter_content(chunk_size=16384):
                    size += len(chunk)
                    if size > 65536:
                        raise SecretAccessError("secret_response_too_large")
                    chunks.append(chunk)
                data = json.loads(b"".join(chunks))
            # The service may return a numeric project identifier even if the
            # request used a project ID. Compare the pinned secret and version.
            if (
                not RESOURCE.fullmatch(data["name"])
                or data["name"].split("/", 2)[-1] != name.split("/", 2)[-1]
            ):
                raise SecretAccessError("secret_resource_mismatch")
            raw = base64.b64decode(data["payload"]["data"], validate=True)
            if not isinstance(raw, bytes) or not 1 <= len(raw) <= 8192:
                raise SecretAccessError("secret_payload_invalid")
            if crc32c(raw) != int(data["payload"]["dataCrc32c"]):
                raise SecretAccessError("secret_checksum_mismatch")
            value = raw.decode("utf-8")
            if any(ord(c) < 33 or ord(c) > 126 for c in value):
                raise SecretAccessError("secret_key_format_invalid")
            return value
        except SecretAccessError:
            raise
        except Exception:
            # Avoid chained SDK errors: they can include sensitive request data.
            raise SecretAccessError(
                "secret_access_failed_check_sdk_adc_iam_and_version"
            ) from None
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("validate", "check"))
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--allow-secret-access", action="store_true")
    args = parser.parse_args(argv)
    if args.command == "check" and not args.allow_secret_access:
        parser.error("check requires --allow-secret-access; validate is offline")
    try:
        source = SecretManagerKeys.from_file(args.config)
        if args.command == "check":
            for provider in source.references:
                # A connectivity check only; no forecast API is called.
                source.get(provider)
        print(
            json.dumps(
                {
                    "status": "ok",
                    "command": args.command,
                    "providers": sorted(source.references),
                    "values_printed": False,
                }
            )
        )
        return 0
    except Exception:
        print(
            json.dumps(
                {
                    "status": "failed",
                    "command": args.command,
                    "reason": "check_configuration_sdk_adc_iam_version_and_checksum",
                }
            )
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
