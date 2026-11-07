import json
import http.client
import io
import unittest
from unittest.mock import patch

from pmaf.providers.protocol import build_request, parse_reply
from pmaf.providers.http import HttpResult, HttpTransport, TransportFailure

MESSAGES = [
    {"role": "system", "content": "Return JSON."},
    {"role": "user", "content": "Question"},
]
PROVIDERS = ["OpenAI", "Anthropic", "Google", "DeepSeek", "Alibaba Cloud"]


class Providers(unittest.TestCase):
    def test_successful_response_accepts_explicit_null_error(self):
        body = {'error': None, 'status': 'completed', 'model': 'fixture-model',
                'output': [{'type': 'message', 'content': [{'type': 'output_text', 'text': 'OK'}]}],
                'usage': {'input_tokens': 24, 'output_tokens': 5}}
        reply = parse_reply(self.wire(), self.result(body))
        self.assertIsNone(reply.error)
        self.assertEqual(reply.answer, 'OK')
        body['error'] = {'code': 'server_error'}
        self.assertEqual(parse_reply(self.wire(), self.result(body)).error, 'invalid_provider_response')

    def wire(self, provider="OpenAI", **kwargs):
        return build_request(provider, "fixture-model", MESSAGES, 256, kwargs)

    def result(self, obj, status=200):
        return HttpResult(status, json.dumps(obj).encode(), "request-123")

    def test_wire_formats_are_independent_and_bound_output(self):
        for provider in PROVIDERS:
            with self.subTest(provider=provider):
                wire = self.wire(provider)
                body = wire.body
                self.assertNotIn("previous_response_id", body)
                self.assertNotIn("tools", body)
                if provider == "OpenAI":
                    self.assertEqual(body["input"], MESSAGES)
                    self.assertEqual(body["max_output_tokens"], 256)
                    self.assertFalse(body["store"])
                elif provider == "Anthropic":
                    self.assertEqual(body["system"], "Return JSON.")
                    self.assertEqual(body["messages"], MESSAGES[1:])
                    self.assertEqual(body["max_tokens"], 256)
                elif provider == "Google":
                    self.assertEqual(
                        body["systemInstruction"]["parts"][0]["text"], "Return JSON."
                    )
                    self.assertEqual(body["generationConfig"]["maxOutputTokens"], 256)
                    self.assertEqual(body["generationConfig"]["candidateCount"], 1)
                else:
                    self.assertEqual(body["messages"], MESSAGES)
                    self.assertEqual(body["max_tokens"], 256)
                    self.assertFalse(body["stream"])

    def test_parameters_cannot_override_model_tools_or_limits(self):
        for key in (
            "model",
            "messages",
            "tools",
            "stream",
            "max_tokens",
            "previous_response_id",
        ):
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.wire(**{key: "unexpected"})
        with self.assertRaises(ValueError):
            self.wire(temperature=float("nan"))
        with self.assertRaises(ValueError):
            build_request("Google", "../unsafe?key=secret", MESSAGES, 256, {})

    def test_openai_reasoning_is_not_answer(self):
        reply = parse_reply(
            self.wire(),
            self.result(
                {
                    "status": "completed",
                    "model": "resolved-model",
                    "output": [
                        {"type": "reasoning", "summary": [{"text": "hidden"}]},
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [
                                {"type": "output_text", "text": '{"value":0.6}'}
                            ],
                        },
                    ],
                    "usage": {"input_tokens": 10, "output_tokens": 20},
                }
            ),
        )
        self.assertEqual(reply.answer, '{"value":0.6}')
        self.assertIsNone(reply.error)
        self.assertEqual(reply.usage, {"input_tokens": 10, "output_tokens": 20})
        self.assertEqual(reply.response_model, "resolved-model")

    def test_anthropic_text_and_cache_token_accounting(self):
        reply = parse_reply(
            self.wire("Anthropic"),
            self.result(
                {
                    "stop_reason": "end_turn",
                    "content": [
                        {"type": "thinking", "thinking": "hidden"},
                        {"type": "text", "text": '{"value":1}'},
                    ],
                    "usage": {
                        "input_tokens": 10,
                        "cache_read_input_tokens": 30,
                        "cache_creation_input_tokens": 20,
                        "output_tokens": 5,
                    },
                }
            ),
        )
        self.assertEqual(reply.answer, '{"value":1}')
        self.assertEqual(reply.usage["input_tokens"], 60)

    def test_google_thought_text_and_tokens(self):
        reply = parse_reply(
            self.wire("Google"),
            self.result(
                {
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "parts": [
                                    {"thought": True, "text": "hidden"},
                                    {"text": '{"value":0.2}'},
                                ]
                            },
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 10,
                        "candidatesTokenCount": 5,
                        "thoughtsTokenCount": 20,
                    },
                }
            ),
        )
        self.assertEqual(reply.answer, '{"value":0.2}')
        self.assertEqual(reply.usage["output_tokens"], 25)

    def test_compatible_apis_ignore_reasoning_content(self):
        for provider in ("DeepSeek", "Alibaba Cloud"):
            reply = parse_reply(
                self.wire(provider),
                self.result(
                    {
                        "choices": [
                            {
                                "finish_reason": "stop",
                                "message": {
                                    "content": '{"value":2}',
                                    "reasoning_content": "hidden",
                                },
                            }
                        ],
                        "usage": {"prompt_tokens": 10, "completion_tokens": 15},
                    }
                ),
            )
            self.assertEqual(reply.answer, '{"value":2}')
            self.assertIsNone(reply.error)

    def test_truncated_or_refused_response_cannot_be_accepted(self):
        samples = [
            (
                "OpenAI",
                {
                    "status": "incomplete",
                    "output": [
                        {
                            "type": "message",
                            "content": [
                                {"type": "output_text", "text": '{"value":0.5}'}
                            ],
                        }
                    ],
                },
            ),
            (
                "Anthropic",
                {
                    "stop_reason": "max_tokens",
                    "content": [{"type": "text", "text": '{"value":0.5}'}],
                },
            ),
            (
                "Google",
                {
                    "candidates": [
                        {
                            "finishReason": "SAFETY",
                            "content": {"parts": [{"text": '{"value":0.5}'}]},
                        }
                    ]
                },
            ),
            (
                "DeepSeek",
                {
                    "choices": [
                        {
                            "finish_reason": "length",
                            "message": {"content": '{"value":0.5}'},
                        }
                    ]
                },
            ),
        ]
        for provider, obj in samples:
            with self.subTest(provider=provider):
                self.assertIsNotNone(
                    parse_reply(self.wire(provider), self.result(obj)).error
                )

    def test_bad_envelopes_and_http_errors_keep_raw(self):
        for raw, status in (
            (b"not json", 200),
            (b"[]", 200),
            (b'{"error":"rejected"}', 429),
        ):
            response = HttpResult(status, raw, None)
            reply = parse_reply(self.wire(), response)
            self.assertIsNotNone(reply.error)
            self.assertEqual(reply.raw, raw)

    def test_network_is_opt_in_and_keys_are_not_logged(self):
        with patch("http.client.HTTPSConnection") as connect:
            with self.assertRaises(ValueError):
                HttpTransport().send(self.wire(), api_key="SECRET", timeout=2)
            connect.assert_not_called()
        self.assertNotIn("SECRET", repr(self.wire()))

    def test_https_request_no_retry_or_redirect_and_exact_raw_body(self):
        with patch("http.client.HTTPSConnection") as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 302
            response.getheader.return_value = "req-1"
            response.read1.side_effect = [b"redirect body", b""]
            result = HttpTransport(enable_paid_calls=True).send(
                self.wire(), api_key="SECRET", timeout=2
            )
            self.assertEqual(result.status, 302)
            self.assertEqual(result.raw, b"redirect body")
            connect.return_value.request.assert_called_once()
            args, kwargs = connect.return_value.request.call_args
            self.assertEqual(args[:2], ("POST", "/v1/responses"))
            self.assertEqual(kwargs["headers"]["Authorization"], "Bearer SECRET")
            self.assertEqual(json.loads(kwargs["body"])["model"], "fixture-model")

    def test_completion_recorder_excludes_provider_reasoning(self):
        from unittest.mock import Mock
        wire = self.wire("DeepSeek")
        body = dict(choices=[dict(finish_reason="stop",
            message=dict(content='{"value":0.5}', reasoning_content="PRIVATE_MARKER"))])
        recorder = Mock(secrets=())
        with patch("http.client.HTTPSConnection") as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "req-1"
            response.read1.side_effect = [json.dumps(body).encode(), b""]
            HttpTransport(enable_paid_calls=True, recorder=recorder).send(
                wire, api_key="SECRET", timeout=2)
        event = recorder.append.call_args
        self.assertEqual(event.kwargs["artifacts"], {"answer":'{"value":0.5}'})
        self.assertNotIn("PRIVATE_MARKER", str(recorder.append.call_args_list))

    def test_connection_exception_is_uncertain_and_sanitized(self):
        with patch("http.client.HTTPSConnection") as connect:
            connect.return_value.request.side_effect = TimeoutError(
                "SECRET in exception"
            )
            with self.assertRaises(TransportFailure) as ctx:
                HttpTransport(enable_paid_calls=True).send(
                    self.wire(), api_key="SECRET", timeout=2
                )
            self.assertEqual(ctx.exception.code, "delivery_uncertain")
            self.assertNotIn("SECRET", str(ctx.exception))
            connect.return_value.request.assert_called_once()

    def test_partial_response_is_retained_on_read_failure(self):
        with patch("http.client.HTTPSConnection") as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = "req-2"
            response.read1.side_effect = [b"partial", TimeoutError()]
            with self.assertRaises(TransportFailure) as ctx:
                HttpTransport(enable_paid_calls=True).send(
                    self.wire(), api_key="SECRET", timeout=2
                )
            self.assertEqual(ctx.exception.partial, b"partial")

    def test_http_parser_detects_truncated_content_length(self):
        class Socket:
            def makefile(self, mode):
                return io.BytesIO(
                    b'HTTP/1.1 200 OK\r\nContent-Length: 100\r\n\r\n{"value":0.5}'
                )

        response = http.client.HTTPResponse(Socket())
        response.begin()
        with patch("http.client.HTTPSConnection") as connect:
            connect.return_value.getresponse.return_value = response
            with self.assertRaises(TransportFailure) as ctx:
                HttpTransport(enable_paid_calls=True).send(
                    self.wire(), api_key="SECRET", timeout=2
                )
            self.assertEqual(ctx.exception.partial, b'{"value":0.5}')

    def test_body_size_limit_is_enforced_without_retry(self):
        with patch("http.client.HTTPSConnection") as connect:
            response = connect.return_value.getresponse.return_value
            response.status = 200
            response.getheader.return_value = None
            response.read1.side_effect = [b"12345"]
            with self.assertRaises(TransportFailure) as ctx:
                HttpTransport(enable_paid_calls=True).send(
                    self.wire(), api_key="SECRET", timeout=2, max_response_bytes=4
                )
            self.assertEqual(ctx.exception.code, "response_too_large")
            connect.return_value.request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
