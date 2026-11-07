"""Non-streaming text contracts. No tools, chat history, retries or JSON repair."""

from dataclasses import dataclass
import math
import re

from ..accounts import json_bytes
from ..configuration import loads

ENDPOINTS = {
    "OpenAI": "https://api.openai.com/v1/responses",
    "Anthropic": "https://api.anthropic.com/v1/messages",
    "DeepSeek": "https://api.deepseek.com/chat/completions",
    "Alibaba Cloud": "https://dashscope-intl.aliyuncs.com/compatible-mode/v1/chat/completions",
}


def endpoint(provider, model):
    if not isinstance(model, str) or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", model
    ):
        raise ValueError("Expected an explicit model ID, not a URL or path")
    if provider == "Google":
        return f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    if provider not in ENDPOINTS:
        raise ValueError("Unsupported provider")
    return ENDPOINTS[provider]


@dataclass(frozen=True)
class WireRequest:
    provider: str
    model: str
    url: str
    body: dict


def build_request(provider, model, messages, max_output_tokens, parameters):
    url = endpoint(provider, model)
    if type(max_output_tokens) is not int or not 1 <= max_output_tokens <= 32768:
        raise ValueError("Set an output token limit in 1..32768")
    if len(messages) != 2 or [m["role"] for m in messages] != ["system", "user"]:
        raise ValueError("Expected one system message and one independent user message")
    if any(
        set(m) != {"role", "content"} or not isinstance(m["content"], str)
        for m in messages
    ):
        raise ValueError("Text messages only")
    allowed = {"temperature", "top_p"}
    if provider in ("Alibaba Cloud", "Google"):
        allowed.add("seed")
    if not isinstance(parameters, dict) or set(parameters) - allowed:
        raise ValueError(
            "Unsupported parameter; cannot override model, limits, tools or history"
        )
    for key, value in parameters.items():
        if key == "seed":
            if type(value) is not int or not 0 <= value <= 2147483647:
                raise ValueError(
                    "Seed is unsupported for this endpoint or outside range"
                )
        elif (
            type(value) not in (int, float)
            or not math.isfinite(value)
            or not 0 <= value <= (2 if key == "temperature" else 1)
        ):
            raise ValueError("Invalid sampling parameter")
    # Copy through serialization: a caller cannot mutate messages after planning.
    messages, parameters = loads(json_bytes(messages)), dict(parameters)
    if provider == "OpenAI":
        body = {
            "model": model,
            "input": messages,
            "max_output_tokens": max_output_tokens,
            "store": False,
            "stream": False,
            **parameters,
        }
    elif provider == "Anthropic":
        body = {
            "model": model,
            "system": messages[0]["content"],
            "messages": messages[1:],
            "max_tokens": max_output_tokens,
            "stream": False,
            **parameters,
        }
    elif provider == "Google":
        config = {"maxOutputTokens": max_output_tokens, "candidateCount": 1}
        config.update({{"top_p": "topP"}.get(k, k): v for k, v in parameters.items()})
        body = {
            "systemInstruction": {"parts": [{"text": messages[0]["content"]}]},
            "contents": [{"role": "user", "parts": [{"text": messages[1]["content"]}]}],
            "generationConfig": config,
        }
    else:
        body = {
            "model": model,
            "messages": messages,
            "max_tokens": max_output_tokens,
            "stream": False,
            **parameters,
        }
        if provider == 'Alibaba Cloud':
            body.update(enable_thinking=True,thinking_budget=max_output_tokens)
    return WireRequest(provider, model, url, body)


@dataclass(frozen=True)
class Reply:
    raw: bytes
    answer: str
    usage: dict
    response_model: str | None
    finish_reason: str | None
    error: str | None


def token(usage, key):
    value = usage.get(key)
    return value if type(value) is int and value >= 0 else None


def total_tokens(usage, base, extras):
    value = token(usage, base)
    if value is None:
        return None
    for key in extras:
        if key in usage:
            extra = token(usage, key)
            if extra is None:
                return None
            value += extra
    return value


def parse_reply(wire, response):
    """Retain the original body even when extraction or completion fails."""
    answer, reason, model, error = "", None, None, None
    usage = {"input_tokens": None, "output_tokens": None}
    if response.status != 200:
        return Reply(response.raw, answer, usage, model, reason, "http_error")
    try:
        data = loads(response.raw)
        if not isinstance(data, dict) or data.get("error") is not None:
            raise ValueError("Malformed provider envelope")
        model = data.get("modelVersion" if wire.provider == "Google" else "model")
        if not isinstance(model, str):
            model = None
        if wire.provider == "OpenAI":
            reason = data.get("status")
            parts = [
                part
                for item in data["output"]
                if item.get("type") == "message"
                for part in item["content"]
            ]
            answer = "".join(p["text"] for p in parts if p.get("type") == "output_text")
            complete = reason == "completed" and not any(
                p.get("type") == "refusal" for p in parts
            )
            if reason == "incomplete" and (data.get("incomplete_details") or {}).get("reason") == "max_output_tokens":
                reason = "max_output_tokens"
            u = data.get("usage") or {}
            usage = {
                "input_tokens": token(u, "input_tokens"),
                "output_tokens": token(u, "output_tokens"),
            }
        elif wire.provider == "Anthropic":
            reason = data.get("stop_reason")
            answer = "".join(
                p["text"] for p in data["content"] if p.get("type") == "text"
            )
            complete = reason == "end_turn"
            u = data.get("usage") or {}
            usage = {
                "input_tokens": total_tokens(
                    u,
                    "input_tokens",
                    ("cache_creation_input_tokens", "cache_read_input_tokens"),
                ),
                "output_tokens": token(u, "output_tokens"),
            }
        elif wire.provider == "Google":
            candidates = data["candidates"]
            if len(candidates) != 1:
                raise ValueError("Expected one candidate")
            candidate = candidates[0]
            reason = candidate.get("finishReason")
            parts = candidate.get("content", {}).get("parts", [])
            answer = "".join(
                p["text"] for p in parts if "text" in p and not p.get("thought", False)
            )
            complete = reason == "STOP" and not any("functionCall" in p for p in parts)
            u = data.get("usageMetadata") or {}
            usage = {
                "input_tokens": token(u, "promptTokenCount"),
                "output_tokens": total_tokens(
                    u, "candidatesTokenCount", ("thoughtsTokenCount",)
                ),
            }
        else:
            if len(data["choices"]) != 1:
                raise ValueError("Expected one completion")
            choice = data["choices"][0]
            reason = choice.get("finish_reason")
            answer = choice["message"].get("content") or ""
            complete = reason == "stop" and not choice["message"].get("tool_calls")
            u = data.get("usage") or {}
            usage = {
                "input_tokens": token(u, "prompt_tokens"),
                "output_tokens": token(u, "completion_tokens"),
            }
        if not isinstance(answer, str):
            raise ValueError("Expected answer text")
        if not complete:
            error = "incomplete_or_refused"
        elif not answer.strip():
            error = "empty_answer"
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        AttributeError,
        RecursionError,
    ):
        error = "invalid_provider_response"
        answer = ""
    if not isinstance(reason, str):
        reason = None
    return Reply(response.raw, answer, usage, model, reason, error)
