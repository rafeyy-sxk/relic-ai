"""Shared adapter for OpenAI-compatible chat-completions APIs.

Groq, OpenAI and Ollama all speak the same wire format, so they differ only in
base URL, environment variable, default model id — and in two fields that are
not as universal as "OpenAI-compatible" suggests:

- **`tool_choice`.** Forcing the call is the design's own guarantee, and
  Ollama's compatibility layer lists `tool_choice` as not supported. Sending
  it there does not fail; it is ignored, which is worse, because the guarantee
  quietly stops holding.
- **the token cap.** OpenAI and Groq read `max_completion_tokens`; Ollama's
  documented field is `max_tokens`, and an unrecognised one means the cap
  silently becomes whatever the server's default is.

So both are adapter-level settings rather than constants, and a provider that
cannot force the call says so in the error when a model answers in prose.

Sources, both read on 2026-09-14: https://docs.ollama.com/openai and
https://platform.openai.com/docs/api-reference/chat.
"""

from __future__ import annotations

import json
import os
from typing import Any

import httpx

from relic.models import Usage
from relic.providers.base import (
    CompletionRequest,
    CompletionResult,
    ProviderError,
    ProviderUnavailableError,
    validate_arguments,
)
from relic.providers.http import post_json

# The field each vendor reads the output cap from.
MAX_COMPLETION_TOKENS = "max_completion_tokens"
MAX_TOKENS = "max_tokens"


class OpenAICompatibleProvider:
    """Calls `POST {base_url}/chat/completions`, forcing a tool call where it can."""

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        model: str,
        api_key_env: str = "",
        api_key: str = "",
        requires_key: bool = True,
        client: httpx.Client | None = None,
        supports_tool_choice: bool = True,
        token_limit_field: str = MAX_COMPLETION_TOKENS,
    ) -> None:
        self._name = name
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key_env = api_key_env
        self._api_key = api_key or (os.environ.get(api_key_env, "") if api_key_env else "")
        self._requires_key = requires_key
        self._client = client
        self._supports_tool_choice = supports_tool_choice
        self._token_limit_field = token_limit_field

    @property
    def name(self) -> str:
        return self._name

    @property
    def model(self) -> str:
        return self._model

    @property
    def base_url(self) -> str:
        return self._base_url

    @property
    def api_key_env(self) -> str:
        return self._api_key_env

    def available(self) -> bool:
        """Whether Relic has what it needs to build the call.

        It does not contact the provider. `relic providers` says so, because a
        column that answers "could this run" with yes for a local server that
        is not listening is worse than no column.
        """
        if self._requires_key and not self._api_key:
            return False
        return bool(self._base_url and self._model)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _payload(self, request: CompletionRequest) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self._model,
            "temperature": request.temperature,
            self._token_limit_field: request.max_tokens,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            "tools": [request.tool.to_openai()],
        }
        if self._supports_tool_choice:
            payload["tool_choice"] = "required"
        return payload

    def complete(self, request: CompletionRequest) -> CompletionResult:
        if self._requires_key and not self._api_key:
            raise ProviderUnavailableError(
                f"{self._name} has no API key. Set {self._api_key_env} in your "
                f"environment or in .env, or run with --provider mock to stay offline."
            )
        body = post_json(
            provider=self._name,
            url=f"{self._base_url}/chat/completions",
            headers=self._headers(),
            payload=self._payload(request),
            client=self._client,
            credential_hint=self._api_key_env or "your credentials",
        )
        return self._parse(body, request)

    def _no_tool_call(self, request: CompletionRequest) -> str:
        if self._supports_tool_choice:
            return (
                f"{self._name} answered with prose instead of calling "
                f"'{request.tool.name}'. Model {self._model} may not support tool use."
            )
        return (
            f"{self._name} answered with prose instead of calling '{request.tool.name}'. "
            f"{self._name} does not accept tool_choice, so the call cannot be forced; "
            f"try a model that calls tools reliably."
        )

    def _parse(self, body: dict[str, Any], request: CompletionRequest) -> CompletionResult:
        choices = body.get("choices") or []
        if not choices:
            raise ProviderError(f"{self._name} returned no choices.")
        message = choices[0].get("message") or {}
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            raise ProviderError(self._no_tool_call(request))
        raw_arguments = tool_calls[0].get("function", {}).get("arguments", "{}")
        try:
            arguments = json.loads(raw_arguments)
        except json.JSONDecodeError as exc:
            raise ProviderError(
                f"{self._name} returned malformed tool arguments: {exc}. "
                f"The reply was probably truncated; raise max_tokens."
            ) from exc
        if not isinstance(arguments, dict):
            raise ProviderError(f"{self._name} returned non-object tool arguments.")
        validate_arguments(request.tool, arguments)

        usage_data = body.get("usage") or {}
        return CompletionResult(
            arguments=arguments,
            model=str(body.get("model") or self._model),
            usage=Usage(
                prompt_tokens=int(usage_data.get("prompt_tokens", 0)),
                completion_tokens=int(usage_data.get("completion_tokens", 0)),
            ),
        )
