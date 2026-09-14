"""Anthropic Claude via the Messages API.

Claude does not use the OpenAI wire format, so this is the one hosted provider
with its own transport: `x-api-key` instead of a bearer token, `input_schema`
instead of `parameters`, a `tool_use` content block instead of `tool_calls`,
and `input_tokens` / `output_tokens` instead of `prompt_tokens` /
`completion_tokens`.
"""

from __future__ import annotations

import os
from typing import Any

import httpx

from relic.config import ProviderConfig
from relic.models import Usage
from relic.providers import register
from relic.providers.base import (
    CompletionRequest,
    CompletionResult,
    Provider,
    ProviderError,
    ProviderUnavailableError,
    validate_arguments,
)

DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_MODEL = "claude-sonnet-5"
API_KEY_ENV = "ANTHROPIC_API_KEY"
API_VERSION = "2023-06-01"
REQUEST_TIMEOUT_SECONDS = 120.0


class AnthropicProvider:
    """Calls `POST {base_url}/v1/messages` forcing one tool."""

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str = "",
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key = api_key or os.environ.get(API_KEY_ENV, "")
        self._client = client

    @property
    def name(self) -> str:
        return "anthropic"

    @property
    def model(self) -> str:
        return self._model

    def available(self) -> bool:
        return bool(self._api_key and self._base_url and self._model)

    def complete(self, request: CompletionRequest) -> CompletionResult:
        if not self._api_key:
            raise ProviderUnavailableError(
                f"anthropic has no API key. Set {API_KEY_ENV} in your environment "
                f"or in .env, or run with --provider mock to stay offline."
            )
        payload: dict[str, Any] = {
            "model": self._model,
            "max_tokens": request.max_tokens,
            "temperature": request.temperature,
            "system": request.system,
            "messages": [{"role": "user", "content": request.user}],
            "tools": [request.tool.to_anthropic()],
            "tool_choice": {"type": "tool", "name": request.tool.name},
        }
        client = self._client or httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS)
        owns_client = self._client is None
        try:
            response = client.post(
                f"{self._base_url}/v1/messages",
                headers={
                    "x-api-key": self._api_key,
                    "anthropic-version": API_VERSION,
                    "content-type": "application/json",
                },
                json=payload,
            )
        except httpx.HTTPError as exc:
            raise ProviderError(f"anthropic transport error: {exc}") from exc
        finally:
            if owns_client:
                client.close()

        if response.status_code in (401, 403):
            raise ProviderUnavailableError(
                f"anthropic rejected the key (HTTP {response.status_code}). Check {API_KEY_ENV}."
            )
        if response.status_code != httpx.codes.OK:
            raise ProviderError(f"anthropic call failed: HTTP {response.status_code}")

        return self._parse(response.json(), request)

    def _parse(self, body: dict[str, Any], request: CompletionRequest) -> CompletionResult:
        blocks = body.get("content") or []
        tool_blocks = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_use"]
        if not tool_blocks:
            raise ProviderError(
                f"anthropic answered with prose instead of calling '{request.tool.name}'."
            )
        arguments = tool_blocks[0].get("input")
        if not isinstance(arguments, dict):
            raise ProviderError("anthropic returned a tool call with no input object.")
        validate_arguments(request.tool, arguments)

        usage_data = body.get("usage") or {}
        return CompletionResult(
            arguments=arguments,
            model=str(body.get("model") or self._model),
            usage=Usage(
                prompt_tokens=int(usage_data.get("input_tokens", 0)),
                completion_tokens=int(usage_data.get("output_tokens", 0)),
            ),
        )


@register("anthropic")
def build_anthropic(config: ProviderConfig) -> Provider:
    return AnthropicProvider(
        base_url=config.base_url or os.environ.get("ANTHROPIC_BASE_URL", "") or DEFAULT_BASE_URL,
        model=config.model or os.environ.get("ANTHROPIC_MODEL", "") or DEFAULT_MODEL,
    )
