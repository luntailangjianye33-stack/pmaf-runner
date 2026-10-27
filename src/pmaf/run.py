"""Connect a pinned account to a synthetic provider and immutable submission store.

The prototype QB remains non-dispatchable. Real HTTPS adapters exist separately;
scheduler.py supplies prototype timing, preflight and synthetic cost reservations.
"""

import argparse
import math
from pathlib import Path

from .accounts import digest, inside, json_bytes, prepare_preview
from .configuration import loads, read_json
from .providers.protocol import build_request, parse_reply
from .providers.http import TransportFailure
from .providers.mock import MockTransport, SimulationClock, SCENARIOS
from .store import Store


def run_mock(
    experiment,
    question_id,
    model_config_id,
    repetition=1,
    *,
    scenario="normal",
    delay_seconds=1,
    clock=None,
    transport=None,
    retry=False,
    timeout_seconds=120,
):
    if (
        type(timeout_seconds) not in (int, float)
        or not math.isfinite(timeout_seconds)
        or not 0 < timeout_seconds <= 120
    ):
        raise ValueError("Transport timeout must be in (0, 120] seconds")
    experiment = Path(experiment).resolve()
    request = prepare_preview(experiment, question_id, model_config_id, repetition)
    schedule = loads(request["payload"]["messages"][1]["content"])["schedule"]
    clock = clock or SimulationClock(schedule["presentation_utc"])
    transport = transport or MockTransport(
        clock, scenario=scenario, delay_seconds=delay_seconds
    )
    if (
        type(clock) is not SimulationClock
        or type(transport) is not MockTransport
        or transport.clock is not clock
    ):
        raise ValueError(
            "Prototype runner accepts only its simulation clock and mock transport"
        )
    runtime = read_json(experiment / "protocol/runtime.json")
    models = read_json(inside(experiment, runtime["models_path"]))["models"]
    model = next(m for m in models if m["config_id"] == model_config_id)
    wire = build_request(
        model["provider"],
        "mock-" + model_config_id,
        request["payload"]["messages"],
        model["max_output_tokens"] or 256,
        model["parameters"],
    )
    exchange = {
        "schema_version": "0.4.0",
        "transport": "mock",
        "provider": wire.provider,
        "api_model_id": wire.model,
        "endpoint": wire.url,
        "wire_request": wire.body,
        "wire_request_sha256": digest(json_bytes(wire.body)),
        "http_status": None,
        "response_model": None,
        "finish_reason": None,
        "error_code": None,
    }
    store = Store(experiment, simulation=True)
    try:
        run_id = store.register(question_id, model_config_id, repetition)
        attempt = store.start_attempt(run_id, clock.now(), retry=retry)
        # No transaction is held during the provider call; there is no retry loop.
        try:
            response = transport.send(wire, timeout=timeout_seconds)
        except TransportFailure as failure:
            exchange.update(http_status=failure.status, error_code=failure.code)
            store.finish_attempt(
                run_id,
                attempt,
                status="transport_error" if failure.not_sent else "uncertain",
                error=failure.code,
                confirmed_not_sent=failure.not_sent,
                raw_response=failure.partial or None,
                provider_request_id=failure.request_id,
                cost_jpy=0,
                exchange=exchange,
            )
        else:
            received = clock.now()
            reply = parse_reply(wire, response)
            exchange.update(
                http_status=response.status,
                response_model=reply.response_model,
                finish_reason=reply.finish_reason,
                error_code=reply.error,
            )
            store.finish_attempt(
                run_id,
                attempt,
                received_at_utc=received,
                raw_response=response.raw,
                answer_text=reply.answer,
                provider_request_id=response.request_id,
                usage=reply.usage,
                cost_jpy=0,
                exchange=exchange,
            )
        return store.summary(run_id)
    finally:
        store.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--experiment", required=True, type=Path)
    parser.add_argument("--question-id", required=True)
    parser.add_argument("--model-config-id", required=True)
    parser.add_argument("--repetition", type=int, default=1)
    parser.add_argument("--scenario", choices=SCENARIOS, default="normal")
    parser.add_argument("--delay-seconds", type=float, default=1)
    args = parser.parse_args()
    result = run_mock(
        args.experiment,
        args.question_id,
        args.model_config_id,
        args.repetition,
        scenario=args.scenario,
        delay_seconds=args.delay_seconds,
    )
    print(json_bytes(result).decode("utf-8"))


if __name__ == "__main__":
    main()
