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
from relic.providers.openai_compat import (
    MAX_BACKOFF_SECONDS,
    OpenAICompatibleProvider,
    parse_duration,
    retry_delay,
)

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
    return CompletionRequest(task="refactor", system="sys", user="usr", tool=TOOL, source="x = 1")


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
def test_an_empty_code_argument_is_rejected_rather_than_written_to_disk() -> None:
    respx.post(ENDPOINT).mock(return_value=httpx.Response(200, json=tool_call_response(code="   ")))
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


def test_a_duration_header_is_read_in_every_form_a_server_sends() -> None:
    assert parse_duration("12") == 12.0
    assert parse_duration("39.667s") == pytest.approx(39.667)
    assert parse_duration("25m55.199s") == pytest.approx(1555.199)
    assert parse_duration("1h2m3s") == 3723.0
    assert parse_duration("500ms") == 0.5
    assert parse_duration("") is None
    assert parse_duration("soon") is None


def test_the_servers_own_retry_timing_is_preferred_over_backoff() -> None:
    response = httpx.Response(429, headers={"retry-after": "30"})
    assert retry_delay(response, attempt=1) == 31.0


def test_a_rate_limit_reset_header_is_used_when_retry_after_is_absent() -> None:
    response = httpx.Response(429, headers={"x-ratelimit-reset-tokens": "39.667s"})
    assert retry_delay(response, attempt=1) == pytest.approx(40.667)


def test_a_long_wait_is_capped_at_one_window() -> None:
    response = httpx.Response(429, headers={"retry-after": "600"})
    assert retry_delay(response, attempt=1) == MAX_BACKOFF_SECONDS


def test_without_a_header_it_backs_off_on_the_attempt_number() -> None:
    response = httpx.Response(429)
    assert retry_delay(response, attempt=1) == 2.0
    assert retry_delay(response, attempt=3) == 6.0


@respx.mock
def test_a_rate_limited_call_waits_for_as_long_as_the_server_asked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    slept: list[float] = []
    monkeypatch.setattr("relic.providers.openai_compat.time.sleep", slept.append)
    respx.post(ENDPOINT).mock(
        side_effect=[
            httpx.Response(429, headers={"x-ratelimit-reset-tokens": "20s"}, json={}),
            httpx.Response(200, json=tool_call_response()),
        ]
    )

    make_provider().complete(make_request())

    assert slept == [21.0]


@respx.mock
def test_a_dropped_connection_is_retried_rather_than_losing_the_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An unattended run of any length will meet one of these."""
    monkeypatch.setattr("relic.providers.openai_compat.time.sleep", lambda _: None)
    route = respx.post(ENDPOINT).mock(
        side_effect=[
            httpx.ReadError("Server disconnected without sending a response."),
            httpx.Response(200, json=tool_call_response()),
        ]
    )

    result = make_provider().complete(make_request())

    assert result.text("summary") == "done"
    assert route.call_count == 2


@respx.mock
def test_a_connection_that_never_recovers_gives_up_and_says_how_often(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("relic.providers.openai_compat.time.sleep", lambda _: None)
    respx.post(ENDPOINT).mock(side_effect=httpx.ConnectError("no route"))
    with pytest.raises(ProviderError, match="after 4 attempts"):
        make_provider().complete(make_request())
