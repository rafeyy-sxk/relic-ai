"""Claude speaks a different wire format, so it gets its own transport tests."""

from __future__ import annotations

import httpx
import pytest
import respx

from relic.config import ProviderConfig
from relic.providers import build
from relic.providers.anthropic import AnthropicProvider
from relic.providers.base import (
    CompletionRequest,
    ProviderError,
    ProviderUnavailableError,
    Tool,
)

ENDPOINT = "https://api.anthropic.test/v1/messages"

TOOL = Tool(
    name="submit_tests",
    description="Submit a generated test module.",
    parameters={
        "type": "object",
        "properties": {"code": {"type": "string"}, "test_count": {"type": "integer"}},
        "required": ["code"],
    },
)


def make_request() -> CompletionRequest:
    return CompletionRequest(task="testgen", system="sys", user="usr", tool=TOOL)


def make_provider(api_key: str = "test-key") -> AnthropicProvider:
    return AnthropicProvider(
        base_url="https://api.anthropic.test", model="claude-sonnet-5", api_key=api_key
    )


@respx.mock
def test_a_tool_use_block_becomes_typed_arguments_and_usage() -> None:
    respx.post(ENDPOINT).mock(
        return_value=httpx.Response(
            200,
            json={
                "model": "claude-sonnet-5",
                "content": [
                    {"type": "text", "text": "thinking"},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "submit_tests",
                        "input": {"code": "def test_x(): pass", "test_count": 1},
                    },
                ],
                "usage": {"input_tokens": 900, "output_tokens": 120},
            },
        )
    )
    result = make_provider().complete(make_request())

    assert result.text("code") == "def test_x(): pass"
    assert result.usage.prompt_tokens == 900
    assert result.usage.completion_tokens == 120


@respx.mock
def test_the_request_uses_anthropic_headers_and_forces_the_tool() -> None:
    route = respx.post(ENDPOINT).mock(
        return_value=httpx.Response(
            200,
            json={
                "content": [{"type": "tool_use", "name": "submit_tests", "input": {"code": "x"}}],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        )
    )
    make_provider().complete(make_request())

    request = route.calls[0].request
    body = __import__("json").loads(request.content)
    assert request.headers["x-api-key"] == "test-key"
    assert request.headers["anthropic-version"] == "2023-06-01"
    assert "authorization" not in request.headers
    assert body["tool_choice"] == {"type": "tool", "name": "submit_tests"}
    assert body["tools"][0]["input_schema"]["required"] == ["code"]


def test_a_missing_key_is_reported_before_any_request() -> None:
    provider = make_provider(api_key="")
    assert provider.available() is False
    with pytest.raises(ProviderUnavailableError, match="ANTHROPIC_API_KEY"):
        provider.complete(make_request())


@respx.mock
def test_text_only_replies_are_an_error() -> None:
    respx.post(ENDPOINT).mock(
        return_value=httpx.Response(200, json={"content": [{"type": "text", "text": "hi"}]})
    )
    with pytest.raises(ProviderError, match="prose instead of calling"):
        make_provider().complete(make_request())


@respx.mock
def test_a_403_reports_the_key_variable() -> None:
    respx.post(ENDPOINT).mock(return_value=httpx.Response(403, json={}))
    with pytest.raises(ProviderUnavailableError, match="ANTHROPIC_API_KEY"):
        make_provider().complete(make_request())


@respx.mock
def test_a_server_error_is_reported_with_its_status() -> None:
    respx.post(ENDPOINT).mock(return_value=httpx.Response(500, json={}))
    with pytest.raises(ProviderError, match="HTTP 500"):
        make_provider().complete(make_request())


@respx.mock
def test_a_transport_failure_is_wrapped() -> None:
    respx.post(ENDPOINT).mock(side_effect=httpx.ConnectError("down"))
    with pytest.raises(ProviderError, match="anthropic transport error"):
        make_provider().complete(make_request())


def test_the_registry_builds_anthropic_with_its_documented_default() -> None:
    provider = build("anthropic", ProviderConfig(name="anthropic"))
    assert provider.name == "anthropic"
    assert provider.model == "claude-sonnet-5"
