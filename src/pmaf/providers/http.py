"""One explicit HTTPS request. No automatic retries, redirects or SDK state."""

from dataclasses import dataclass
import http.client
import math
import time
from urllib.parse import urlsplit

from ..accounts import json_bytes
from .protocol import endpoint


@dataclass(frozen=True)
class HttpResult:
    status: int
    raw: bytes
    request_id: str | None


class TransportFailure(Exception):
    def __init__(
        self, code, *, partial=b"", status=None, request_id=None, not_sent=False
    ):
        # Never copy exception messages, authorization headers or keys into logs.
        super().__init__(code)
        self.code = code
        self.partial = partial
        self.status = status
        self.request_id = request_id
        self.not_sent = not_sent


class HttpTransport:
    def __init__(self, *, enable_paid_calls=False, key_source=None):
        self.enable_paid_calls = enable_paid_calls is True
        self.key_source = key_source

    def send(self, wire, *, api_key=None, timeout, max_response_bytes=2 * 1024 * 1024):
        if not self.enable_paid_calls:
            raise ValueError("Paid network calls are disabled")
        if wire.url != endpoint(wire.provider, wire.model):
            raise ValueError("Unapproved API endpoint")
        if self.key_source is not None:
            if api_key is not None:
                raise ValueError("Choose one credential source")
            from ..secrets import SecretAccessError

            try:
                api_key = self.key_source.get(wire.provider)
            except Exception:
                raise SecretAccessError("credential_access_failed") from None
        if (
            not isinstance(api_key, str)
            or not api_key
            or any(c in api_key for c in "\r\n")
        ):
            raise ValueError(
                "Supply a valid API credential outside saved configuration"
            )
        if (
            type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= 600
        ):
            raise ValueError("Timeout must be in (0, 600] seconds")
        if (
            type(max_response_bytes) is not int
            or not 1 <= max_response_bytes <= 2 * 1024 * 1024
        ):
            raise ValueError("Invalid response byte limit")
        body = json_bytes(wire.body)
        if len(body) > 512 * 1024:
            raise ValueError("Input exceeds connection-test byte limit")
        headers = {"Content-Type": "application/json", "Accept-Encoding": "identity"}
        if wire.provider == "Anthropic":
            headers.update({"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        elif wire.provider == "Google":
            headers["x-goog-api-key"] = api_key
        else:
            headers["Authorization"] = "Bearer " + api_key
        url = urlsplit(wire.url)
        deadline = time.monotonic() + timeout
        connection = http.client.HTTPSConnection(url.hostname, timeout=timeout)
        chunks, size, status, request_id = [], 0, None, None
        try:
            connection.request("POST", url.path, body=body, headers=headers)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError()
            if connection.sock is not None:
                connection.sock.settimeout(remaining)
            response = connection.getresponse()
            status = response.status
            request_id = response.getheader("x-request-id") or response.getheader(
                "request-id"
            )
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError()
                if connection.sock is not None:
                    connection.sock.settimeout(remaining)
                chunk = response.read1(min(65536, max_response_bytes - size + 1))
                if not chunk:
                    if type(response.length) is int and response.length > 0:
                        raise http.client.IncompleteRead(b"", response.length)
                    break
                chunks.append(chunk)
                size += len(chunk)
                if size > max_response_bytes:
                    raise TransportFailure(
                        "response_too_large",
                        partial=b"".join(chunks),
                        status=status,
                        request_id=request_id,
                    )
            return HttpResult(status, b"".join(chunks), request_id)
        except (OSError, http.client.HTTPException) as failure:
            if isinstance(failure, http.client.IncompleteRead) and failure.partial:
                chunks.append(failure.partial)
            raise TransportFailure(
                "delivery_uncertain",
                partial=b"".join(chunks),
                status=status,
                request_id=request_id,
            ) from None
        finally:
            connection.close()
