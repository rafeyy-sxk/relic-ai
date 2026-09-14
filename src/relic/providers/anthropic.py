"""Anthropic Claude via the Messages API.

Claude does not use the OpenAI wire format, so this is the one hosted provider
with its own request and response shape: `x-api-key` instead of a bearer token,
`input_schema` instead of `parameters`, a `tool_use` content block instead of
`tool_calls`, and `input_tokens` / `output_tokens` instead of `prompt_tokens` /
`completion_tokens`. The retrying and rate-limit handling it shares with
everything else, from `providers/http.py`.

**No sampling parameters are sent.** The Messages API documentation, read on
2026-09-14 at https://platform.claude.com/docs/en/api/messages, marks
`temperature`, `top_p` and `top_k` deprecated: "Models released after Claude
Opus 4.6 do not support setting temperature. A value of 1.0 will be accepted
for backwards compatibility, all other values will be rejected with a 400
error." `claude-sonnet-5` is such a model, and `CompletionRequest.temperature`
defaults to 0.1, so sending it meant this adapter could not complete a single
real call. Omitting the field is valid for every model, old and new.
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
from relic.providers.http import post_json

DEFAULT_BASE_URL = "https://api.anthropic.com"
DEFAULT_MODEL = "claude-sonnet-5"
API_KEY_ENV = "ANTHROPIC_API_KEY"
API_VERSION = "2023-06-01"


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

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def api_key_env(self) -> str:
        return API_KEY_ENV

    def available(self) -> bool:
        """Whether Relic has what it needs to build the call, not whether it works."""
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
            "system": request.system,
            "messages": [{"role": "user", "content": request.user}],
            "tools": [request.tool.to_anthropic()],
            "tool_choice": {"type": "tool", "name": request.tool.name},
        }
        body = post_json(
            provider="anthropic",
            url=f"{self._base_url}/v1/messages",
            headers={
                "x-api-key": self._api_key,
                "anthropic-version": API_VERSION,
                "content-type": "application/json",
            },
            payload=payload,
            client=self._client,
            credential_hint=API_KEY_ENV,
        )
        return self._parse(body, request)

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
