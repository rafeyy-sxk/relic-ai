"""Every vendor adapter, against faked HTTP at the host it would really call.

The four vendor modules are thin builders over a shared transport, and the
shared transport was the only thing with a faked-HTTP test. That left the four
strings each builder actually contributes — the host, the key environment
variable, the model default, and the two payload fields that are not universal
— asserted nowhere. A reviewer planted a wrong base URL and a wrong key
variable in `groq.py`, `openai.py` and `ollama.py`, and 259 tests stayed green.

So every test here goes through `build(...)`, exactly as the CLI does, and
every route is registered at the real host. A typo in a base URL means the
route is never called and the test fails.
"""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
import respx

from relic.config import ProviderConfig
from relic.providers import build
from relic.providers.base import CompletionRequest, Tool

TOOL = Tool(
    name="submit_refactor",
    description="Submit refactored source.",
    parameters={
        "type": "object",
        "properties": {"code": {"type": "string"}},
        "required": ["code"],
    },
)

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
OPENAI_URL = "https://api.openai.com/v1/chat/completions"
OLLAMA_URL = "http://localhost:11434/v1/chat/completions"
ANTHROPIC_URL = "https://api.anthropic.com/v1/messages"


def request() -> CompletionRequest:
    return CompletionRequest(task="refactor", system="sys", user="usr", tool=TOOL, source="x = 1")


def openai_style_response() -> dict[str, Any]:
    return {
        "model": "whatever-the-server-says",
        "choices": [
            {
                "message": {
                    "tool_calls": [
                        {
                            "function": {
                                "name": "submit_refactor",
                                "arguments": json.dumps({"code": "x = 2"}),
                            }
                        }
                    ]
                }
            }
        ],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }


def anthropic_style_response() -> dict[str, Any]:
    return {
        "model": "claude-sonnet-5",
        "content": [{"type": "tool_use", "name": "submit_refactor", "input": {"code": "x = 2"}}],
        "usage": {"input_tokens": 10, "output_tokens": 5},
    }


def sent_body(route: respx.Route) -> dict[str, Any]:
    body: dict[str, Any] = json.loads(route.calls[0].request.content)
    return body


# --- the two bearer-token vendors -------------------------------------------


@pytest.mark.parametrize(
    ("name", "url", "key_env", "default_model"),
    [
        ("groq", GROQ_URL, "GROQ_API_KEY", "openai/gpt-oss-120b"),
        ("openai", OPENAI_URL, "OPENAI_API_KEY", "gpt-4o-mini"),
    ],
)
@respx.mock
def test_the_adapter_calls_its_real_host_with_its_real_key_variable(
    name: str,
    url: str,
    key_env: str,
    default_model: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(key_env, "test-key")
    route = respx.post(url).mock(return_value=httpx.Response(200, json=openai_style_response()))

    provider = build(name, ProviderConfig(name=name))
    assert provider.model == default_model
    assert provider.available() is True
    result = provider.complete(request())

    assert result.arguments == {"code": "x = 2"}
    assert route.called, f"{name} did not call {url}"
    assert route.calls[0].request.headers["authorization"] == "Bearer test-key"
    body = sent_body(route)
    assert body["model"] == default_model
    assert body["tool_choice"] == "required"
    assert body["max_completion_tokens"] == 8000
    assert "max_tokens" not in body


@pytest.mark.parametrize(
    ("name", "key_env"),
    [("groq", "GROQ_API_KEY"), ("openai", "OPENAI_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY")],
)
def test_the_adapter_reads_the_key_from_the_variable_the_docs_name(
    name: str, key_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A typo in the variable name makes every hosted run say "no key" forever."""
    assert build(name, ProviderConfig(name=name)).available() is False

    monkeypatch.setenv(key_env, "test-key")
    assert build(name, ProviderConfig(name=name)).available() is True

    monkeypatch.delenv(key_env)
    monkeypatch.setenv(f"{key_env}_TYPO", "test-key")
    assert build(name, ProviderConfig(name=name)).available() is False


@pytest.mark.parametrize(
    ("name", "base_env", "model_env"),
    [
        ("groq", "GROQ_BASE_URL", "GROQ_MODEL"),
        ("openai", "OPENAI_BASE_URL", "OPENAI_MODEL"),
        ("ollama", "OLLAMA_BASE_URL", "OLLAMA_MODEL"),
        ("anthropic", "ANTHROPIC_BASE_URL", "ANTHROPIC_MODEL"),
    ],
)
def test_the_host_and_model_can_be_pointed_somewhere_else(
    name: str, base_env: str, model_env: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(base_env, "https://proxy.example.test/v1")
    monkeypatch.setenv(model_env, "some-other-model")

    provider = build(name, ProviderConfig(name=name))

    assert provider.base_url == "https://proxy.example.test/v1"  # type: ignore[attr-defined]
    assert provider.model == "some-other-model"


# --- ollama: keyless, and two fields its API does not accept -----------------


@respx.mock
def test_ollama_calls_localhost_and_sends_no_authorization_header() -> None:
    route = respx.post(OLLAMA_URL).mock(
        return_value=httpx.Response(200, json=openai_style_response())
    )

    provider = build("ollama", ProviderConfig(name="ollama"))
    assert provider.model == "qwen2.5-coder"
    assert provider.available() is True, "no key is needed for a local server"
    provider.complete(request())

    assert route.called
    assert "authorization" not in route.calls[0].request.headers


@respx.mock
def test_ollama_sends_max_tokens_and_no_tool_choice() -> None:
    """Both were sent and both were ignored, which is worse than an error.

    https://docs.ollama.com/openai lists `tool_choice` as not supported and
    names `max_tokens` as the cap it reads, so the 8000-token ceiling was
    silently replaced by the server default and the forced call was not forced.
    """
    route = respx.post(OLLAMA_URL).mock(
        return_value=httpx.Response(200, json=openai_style_response())
    )

    build("ollama", ProviderConfig(name="ollama")).complete(request())

    body = sent_body(route)
    assert "tool_choice" not in body
    assert body["max_tokens"] == 8000
    assert "max_completion_tokens" not in body
    assert body["tools"][0]["function"]["name"] == "submit_refactor"


@respx.mock
def test_ollama_says_the_call_could_not_be_forced_when_a_model_answers_in_prose() -> None:
    respx.post(OLLAMA_URL).mock(
        return_value=httpx.Response(200, json={"choices": [{"message": {"content": "sure!"}}]})
    )

    with pytest.raises(Exception, match="does not accept tool_choice"):
        build("ollama", ProviderConfig(name="ollama")).complete(request())


# --- anthropic: its own wire format, and no sampling parameters --------------


@respx.mock
def test_anthropic_calls_the_messages_api_with_its_own_headers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    route = respx.post(ANTHROPIC_URL).mock(
        return_value=httpx.Response(200, json=anthropic_style_response())
    )

    provider = build("anthropic", ProviderConfig(name="anthropic"))
    assert provider.model == "claude-sonnet-5"
    result = provider.complete(request())

    assert result.arguments == {"code": "x = 2"}
    assert route.called
    headers = route.calls[0].request.headers
    assert headers["x-api-key"] == "test-key"
    assert headers["anthropic-version"] == "2023-06-01"
    assert "authorization" not in headers


@respx.mock
def test_anthropic_sends_no_sampling_parameters(monkeypatch: pytest.MonkeyPatch) -> None:
    """The defect that stopped this adapter completing a single real call.

    Messages API docs, read 2026-09-14: "Models released after Claude Opus 4.6
    do not support setting temperature. A value of 1.0 will be accepted for
    backwards compatibility, all other values will be rejected with a 400
    error." The default model is such a model and the request default is 0.1.
    """
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    route = respx.post(ANTHROPIC_URL).mock(
        return_value=httpx.Response(200, json=anthropic_style_response())
    )

    build("anthropic", ProviderConfig(name="anthropic")).complete(request())

    body = sent_body(route)
    assert "temperature" not in body
    assert "top_p" not in body
    assert "top_k" not in body
    assert body["max_tokens"] == 8000
    assert body["tool_choice"] == {"type": "tool", "name": "submit_refactor"}
    assert body["tools"][0]["input_schema"]["required"] == ["code"]


@respx.mock
def test_anthropic_honours_a_rate_limit_instead_of_losing_the_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The README sold this as adapter-layer behaviour; it lived in one adapter."""
    slept: list[float] = []
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr("relic.providers.http.time.sleep", slept.append)
    route = respx.post(ANTHROPIC_URL).mock(
        side_effect=[
            httpx.Response(429, headers={"retry-after": "30"}, json={"error": {"message": "slow"}}),
            httpx.Response(200, json=anthropic_style_response()),
        ]
    )

    result = build("anthropic", ProviderConfig(name="anthropic")).complete(request())

    assert result.arguments == {"code": "x = 2"}
    assert route.call_count == 2
    assert slept == [31.0], "the server said 30 seconds, plus a second of slack"


@respx.mock
def test_anthropic_says_why_a_call_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    """It used to discard the body, so a 400 said only "HTTP 400"."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    respx.post(ANTHROPIC_URL).mock(
        return_value=httpx.Response(
            400, json={"error": {"message": "temperature: unsupported for this model"}}
        )
    )

    with pytest.raises(Exception, match="temperature: unsupported for this model"):
        build("anthropic", ProviderConfig(name="anthropic")).complete(request())
