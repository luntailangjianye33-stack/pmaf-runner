"""Load private credentials without shell evaluation or value-bearing diagnostics."""

import argparse
import json
from pathlib import Path

from .secrets import SecretAccessError, SecretManagerKeys

VARIABLES = {
    "OpenAI": "OPENAI_API_KEY",
    "Anthropic": "ANTHROPIC_API_KEY",
    "Google": "GOOGLE_API_KEY",
    "DeepSeek": "DEEPSEEK_API_KEY",
    "Alibaba Cloud": "DASHSCOPE_API_KEY",
}


class PrivateFileKeys:
    """Read only the five documented assignments; never execute a dotenv file."""

    def __init__(self, path):
        self.path = Path(path)

    def get(self, provider):
        if provider not in VARIABLES:
            raise SecretAccessError("unsupported_credential_provider")
        try:
            raw = self.path.read_bytes()
            if len(raw) > 65536:
                raise ValueError()
            values = {}
            for line in raw.decode("utf-8-sig").splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                name, separator, value = line.partition("=")
                name, value = name.strip(), value.strip()
                if not separator or name not in VARIABLES.values() or name in values:
                    raise ValueError()
                if value.startswith(("'", '"')):
                    if len(value) < 2 or value[-1] != value[0]:
                        raise ValueError()
                    value = value[1:-1]
                values[name] = value
            key = values.get(VARIABLES[provider], "")
            if not key or len(key) > 8192 or any(ord(c) < 33 or ord(c) > 126 for c in key):
                raise ValueError()
            if any(marker in key.lower() for marker in ("your_api", "replace_me", "paste_here")):
                raise ValueError()
            return key
        except Exception:
            raise SecretAccessError("credential_file_missing_or_invalid") from None


def from_config(path):
    """The configuration contains paths only, never credential values."""
    try:
        config = json.loads(Path(path).read_text(encoding="utf-8"))
        if set(config) != {"kind", "path"}:
            raise ValueError()
        location = Path(config["path"])
        if not location.is_absolute():
            raise ValueError()
        if config["kind"] == "private_env":
            return PrivateFileKeys(location)
        if config["kind"] == "secret_manager":
            return SecretManagerKeys.from_file(location)
        raise ValueError()
    except Exception:
        raise SecretAccessError("credential_source_configuration_invalid") from None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--allow-secret-access", action="store_true")
    args = parser.parse_args(argv)
    try:
        source = from_config(args.config)
        if isinstance(source, SecretManagerKeys) and not args.allow_secret_access:
            raise SecretAccessError("secret_access_flag_required")
        status = {}
        for provider in VARIABLES:
            try:
                source.get(provider)
                status[provider] = "configured"
            except Exception:
                status[provider] = "missing_or_invalid"
        ok = all(value == "configured" for value in status.values())
        print(json.dumps({"status": "ok" if ok else "incomplete", "providers": status,
                          "values_printed": False, "model_api_called": False}))
        return 0 if ok else 1
    except Exception:
        print(json.dumps({"status": "failed", "reason": "credential_source_unavailable",
                          "values_printed": False, "model_api_called": False}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
