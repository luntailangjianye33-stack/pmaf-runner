"""Synthetic provider envelopes. These values are not model forecasts."""

from datetime import timedelta

from ..accounts import json_bytes
from ..configuration import utc_time
from .http import HttpResult, TransportFailure

SCENARIOS = (
    "normal",
    "invalid",
    "not_sent",
    "lost",
    "partial",
    "http_error",
    "incomplete",
)


class SimulationClock:
    def __init__(self, start):
        self.time = utc_time(start)

    def now(self):
        return self.time.isoformat().replace("+00:00", "Z")

    def advance(self, seconds):
        self.time += timedelta(seconds=seconds)


class MockTransport:
    def __init__(
        self, clock, *, scenario="normal", delay_seconds=1, answer='{"value":0.5}'
    ):
        if scenario not in SCENARIOS:
            raise ValueError("Unknown mock scenario")
        if type(delay_seconds) not in (int, float) or not 0 <= delay_seconds <= 86400:
            raise ValueError("Invalid simulation delay")
        self.clock, self.scenario, self.delay, self.answer = (
            clock,
            scenario,
            delay_seconds,
            answer,
        )
        self.calls = 0

    def send(self, wire, *, timeout):
        self.calls += 1
        self.clock.advance(min(self.delay, timeout))
        if self.scenario == "not_sent":
            raise TransportFailure("mock_not_sent", not_sent=True)
        if self.scenario in ("lost", "partial") or self.delay > timeout:
            raise TransportFailure(
                "delivery_uncertain",
                partial=b'{"partial":' if self.scenario == "partial" else b"",
            )
        if self.scenario == "http_error":
            return HttpResult(
                429, b'{"error":{"message":"synthetic rate limit"}}', "mock-request"
            )
        answer = "not JSON" if self.scenario == "invalid" else self.answer
        incomplete = self.scenario == "incomplete"
        if wire.provider == "OpenAI":
            obj = {
                "model": wire.model,
                "status": "incomplete" if incomplete else "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": answer}],
                    }
                ],
                "usage": {"input_tokens": 100, "output_tokens": 10},
            }
        elif wire.provider == "Anthropic":
            obj = {
                "model": wire.model,
                "stop_reason": "max_tokens" if incomplete else "end_turn",
                "content": [{"type": "text", "text": answer}],
                "usage": {"input_tokens": 100, "output_tokens": 10},
            }
        elif wire.provider == "Google":
            obj = {
                "modelVersion": wire.model,
                "candidates": [
                    {
                        "finishReason": "MAX_TOKENS" if incomplete else "STOP",
                        "content": {"parts": [{"text": answer}]},
                    }
                ],
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10},
            }
        else:
            obj = {
                "model": wire.model,
                "choices": [
                    {
                        "finish_reason": "length" if incomplete else "stop",
                        "message": {"content": answer},
                    }
                ],
                "usage": {"prompt_tokens": 100, "completion_tokens": 10},
            }
        return HttpResult(200, json_bytes(obj), "mock-request")
