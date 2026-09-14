"""The shared OpenAI-compatible transport, exercised against faked HTTP.

No test here reaches a network. `respx` intercepts at the httpx transport layer,
so the request the provider would really send is the one being asserted on.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from relic.config import ProviderConfig
from relic.providers import build
from relic.providers.base import (
    CompletionRequest,
    ProviderError,
    ProviderUnavailableError,
    Tool,
)
from relic.providers.openai_compat import OpenAICompatibleProvider

BASE_URL = "https://api.example.test/v1"
ENDPOINT = f"{BASE_URL}/chat/completions"

TOOL = Tool(
    name="submit_refactor",
    description="Submit refactored source.",
    parameters={
        "type": "object",
        "properties": {"code": {"type": "string"}, "summary": {"type": "string"}},
        "required": ["code", "summary"],
    },
)


def make_request() -> CompletionRequest:
    return CompletionRequest(
        task="refactor", system="sys", user="usr", tool=TOOL, source="x = 1"
    )


def make_provider(**overrides: object) -> OpenAICompatibleProvider:
    kwargs: dict[str, object] = {
        "name": "example",
        "base_url": BASE_URL,
        "model": "test-model",
        "api_key_env": "EXAMPLE_API_KEY",
        "api_key": "test-key",
    }
    kwargs.update(overrides)
    return OpenAICompatibleProvider(**kwargs)  # type: ignore[arg-type]


def raw_tool_call(arguments: str) -> dict[str, object]:
    """A response whose tool-call arguments are exactly this string."""
    return {
        "choices": [
            {
                "message": {
                    "tool_calls": [
                        {"function": {"name": "submit_refactor", "arguments": arguments}}
                    ]
                }
            }
        ]
    }


def tool_call_response(code: str = "x = 2", summary: str = "done") -> dict[str, object]:
    import json

    return {
        "model": "test-model",
        "choices": [
            {
                "finish_reason": "tool_calls",
                "message": {
                    "tool_calls": [
                        {
                            "function": {
                                "name": "submit_refactor",
                                "arguments": json.dumps({"code": code, "summary": summary}),
                            }
                        }
                    ]
                },
            }
        ],
        "usage": {"prompt_tokens": 120, "completion_tokens": 34, "total_tokens": 154},
    }


@respx.mock
def test_a_tool_call_becomes_typed_arguments_and_usage() -> None:
    route = respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=tool_call_response()))

    result = make_provider().complete(make_request())

    assert result.arguments == {"code": "x = 2", "summary": "done"}
    assert result.text("code") == "x = 2"
    assert result.usage.prompt_tokens == 120
    assert result.usage.completion_tokens == 34
    assert result.usage.total_tokens == 154
    assert route.called


@respx.mock
def test_the_request_forces_a_tool_call() -> None:
    route = respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=tool_call_response()))

    make_provider().complete(make_request())

    sent = route.calls[0].request
    body = __import__("json").loads(sent.content)
    assert body["tool_choice"] == "required"
    assert body["tools"][0]["function"]["name"] == "submit_refactor"
    assert body["model"] == "test-model"
    assert sent.headers["authorization"] == "Bearer test-key"


def test_a_missing_key_is_reported_before_any_request_is_made() -> None:
    provider = make_provider(api_key="")
    assert provider.available() is False
    with pytest.raises(ProviderUnavailableError, match="EXAMPLE_API_KEY"):
        provider.complete(make_request())


@respx.mock
def test_prose_instead_of_a_tool_call_is_an_error_not_a_silent_pass() -> None:
    respx.post(ENDPOINT).mock(
        return_value=httpx.Response(
            200, json={"choices": [{"message": {"content": "Sure! Here is the code."}}]}
        )
    )
    with pytest.raises(ProviderError, match="prose instead of calling"):
        make_provider().complete(make_request())


@respx.mock
def test_a_tool_call_missing_a_required_argument_is_rejected() -> None:
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=raw_tool_call('{"code":"x"}')))
    with pytest.raises(ProviderError, match="required argument"):
        make_provider().complete(make_request())


@respx.mock
def test_truncated_json_arguments_say_what_to_do_about_it() -> None:
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=raw_tool_call('{"code": "x')))
    with pytest.raises(ProviderError, match="raise max_tokens"):
        make_provider().complete(make_request())


@respx.mock
def test_a_401_is_an_unavailable_provider_not_a_retry() -> None:
    route = respx.post(ENDPOINT).mock(
        return_value=httpx.Response(401, json={"error": {"message": "Invalid API Key"}})
    )
    with pytest.raises(ProviderUnavailableError, match="rejected the key"):
        make_provider().complete(make_request())
    assert route.call_count == 1


@respx.mock
def test_a_429_is_retried_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("relic.providers.openai_compat.time.sleep", lambda _: None)
    route = respx.post(ENDPOINT).mock(
        side_effect=[
            httpx.Response(429, json={"error": {"message": "slow down"}}),
            httpx.Response(200, json=tool_call_response()),
        ]
    )
    result = make_provider().complete(make_request())
    assert result.text("summary") == "done"
    assert route.call_count == 2


@respx.mock
def test_persistent_rate_limiting_gives_up_and_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("relic.providers.openai_compat.time.sleep", lambda _: None)
    respx.post(ENDPOINT).mock(return_value=httpx.Response(429, json={"error": "busy"}))
    with pytest.raises(ProviderError, match="HTTP 429"):
        make_provider().complete(make_request())


@respx.mock
def test_a_transport_failure_is_wrapped_with_the_provider_name() -> None:
    respx.post(ENDPOINT).mock(side_effect=httpx.ConnectError("no route"))
    with pytest.raises(ProviderError, match="example transport error"):
        make_provider().complete(make_request())


@respx.mock
def test_an_empty_code_argument_is_rejected_rather_than_written_to_disk() -> None:
    respx.post(ENDPOINT).mock(
        return_value=httpx.Response(200, json=tool_call_response(code="   "))
    )
    result = make_provider().complete(make_request())
    with pytest.raises(ProviderError, match="no usable 'code'"):
        result.text("code")


def test_ollama_needs_no_key_to_be_available() -> None:
    provider = build("ollama", ProviderConfig(name="ollama"))
    assert provider.available() is True
    assert provider.model == "qwen2.5-coder"


def test_groq_defaults_to_an_open_weight_model_on_the_groq_host() -> None:
    provider = build("groq", ProviderConfig(name="groq"))
    assert provider.model == "openai/gpt-oss-120b"
    assert provider.available() is False  # no key in the test environment
