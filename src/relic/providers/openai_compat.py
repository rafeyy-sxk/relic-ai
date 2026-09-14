"""Shared transport for OpenAI-compatible chat-completions APIs.

Groq, OpenAI and Ollama all speak the same wire format, so they differ only in
base URL, environment variable and default model id. Each of those is a small
module; this is the part they share.
"""

from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import httpx

from relic.logging_setup import get_logger
from relic.models import Usage
from relic.providers.base import (
    CompletionRequest,
    CompletionResult,
    ProviderError,
    ProviderUnavailableError,
    validate_arguments,
)

logger = get_logger(__name__)

MAX_ATTEMPTS = 4
BACKOFF_SECONDS = 2.0
# A rate-limit window is a minute, so waiting slightly longer than one is the
# most a single retry ever needs.
MAX_BACKOFF_SECONDS = 65.0
REQUEST_TIMEOUT_SECONDS = 120.0
_RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})

# Servers say when to come back, in two ways. Retry-After is the standard one;
# the x-ratelimit-reset-* pair is what Groq sends alongside a 429, in Go
# duration form ("39.667s", "25m55.199s").
_RETRY_HEADERS = ("retry-after", "x-ratelimit-reset-tokens", "x-ratelimit-reset-requests")
_DURATION_PATTERN = re.compile(r"(\d+(?:\.\d+)?)(h|ms|m|s)")


class OpenAICompatibleProvider:
    """Calls `POST {base_url}/chat/completions` with a required tool call."""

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
    ) -> None:
        self._name = name
        self._base_url = base_url.rstrip("/")
        self._model = model
        self._api_key_env = api_key_env
        self._api_key = api_key or (os.environ.get(api_key_env, "") if api_key_env else "")
        self._requires_key = requires_key
        self._client = client

    @property
    def name(self) -> str:
        return self._name

    @property
    def model(self) -> str:
        return self._model

    def available(self) -> bool:
        if self._requires_key and not self._api_key:
            return False
        return bool(self._base_url and self._model)

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _payload(self, request: CompletionRequest) -> dict[str, Any]:
        return {
            "model": self._model,
            "temperature": request.temperature,
            "max_completion_tokens": request.max_tokens,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            "tools": [request.tool.to_openai()],
            "tool_choice": "required",
        }

    def complete(self, request: CompletionRequest) -> CompletionResult:
        if self._requires_key and not self._api_key:
            raise ProviderUnavailableError(
                f"{self._name} has no API key. Set {self._api_key_env} in your "
                f"environment or in .env, or run with --provider mock to stay offline."
            )
        body = self._post(self._payload(request))
        return self._parse(body, request)

    def _post(self, payload: dict[str, Any]) -> dict[str, Any]:
        url = f"{self._base_url}/chat/completions"
        client = self._client or httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS)
        owns_client = self._client is None
        last_error = ""
        try:
            for attempt in range(1, MAX_ATTEMPTS + 1):
                # A dropped connection is retried like a 503. An unattended run
                # of any length will meet one, and losing a file to it wastes
                # the tokens already spent on that file.
                try:
                    response = client.post(url, headers=self._headers(), json=payload)
                except httpx.HTTPError as exc:
                    last_error = f"transport error: {exc}"
                    if attempt == MAX_ATTEMPTS:
                        raise ProviderError(
                            f"{self._name} {last_error} after {MAX_ATTEMPTS} attempts"
                        ) from exc
                    self._wait(BACKOFF_SECONDS * attempt, attempt, last_error)
                    continue

                if response.status_code == httpx.codes.OK:
                    parsed: dict[str, Any] = response.json()
                    return parsed
                last_error = _describe(response)
                if response.status_code in (401, 403):
                    raise ProviderUnavailableError(
                        f"{self._name} rejected the key ({response.status_code}). "
                        f"Check {self._api_key_env or 'your credentials'}. {last_error}"
                    )
                if response.status_code not in _RETRYABLE_STATUS or attempt == MAX_ATTEMPTS:
                    raise ProviderError(f"{self._name} call failed: {last_error}")
                self._wait(retry_delay(response, attempt), attempt, last_error)
        finally:
            if owns_client:
                client.close()
        raise ProviderError(f"{self._name} call failed after {MAX_ATTEMPTS} attempts: {last_error}")

    def _wait(self, delay: float, attempt: int, reason: str) -> None:
        logger.warning(
            "provider retry",
            extra={
                "provider": self._name,
                "attempt": attempt,
                "sleep_s": round(delay, 1),
                "status": reason,
            },
        )
        time.sleep(delay)

    def _parse(self, body: dict[str, Any], request: CompletionRequest) -> CompletionResult:
        choices = body.get("choices") or []
        if not choices:
            raise ProviderError(f"{self._name} returned no choices.")
        message = choices[0].get("message") or {}
        tool_calls = message.get("tool_calls") or []
        if not tool_calls:
            raise ProviderError(
                f"{self._name} answered with prose instead of calling "
                f"'{request.tool.name}'. Model {self._model} may not support tool use."
            )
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


def parse_duration(raw: str) -> float | None:
    """Read a wait in seconds from a header value.

    Accepts a bare number of seconds and Go duration strings, which is what
    rate-limit reset headers actually contain.
    """
    text = raw.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        pass
    units = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
    matches = _DURATION_PATTERN.findall(text)
    if not matches:
        return None
    return sum(float(amount) * units[unit] for amount, unit in matches)


def retry_delay(response: httpx.Response, attempt: int) -> float:
    """How long to wait before retrying, preferring what the server said."""
    for header in _RETRY_HEADERS:
        value = response.headers.get(header)
        seconds = parse_duration(value) if value else None
        if seconds is not None and seconds > 0:
            # A second of slack, because the window closes on the server clock.
            return min(seconds + 1.0, MAX_BACKOFF_SECONDS)
    return min(BACKOFF_SECONDS * attempt, MAX_BACKOFF_SECONDS)


def _describe(response: httpx.Response) -> str:
    """A short, safe description of a failed response. Never echoes headers."""
    try:
        payload = response.json()
        detail = payload.get("error", payload)
        message = detail.get("message") if isinstance(detail, dict) else str(detail)
    except (ValueError, AttributeError):
        message = response.text[:200]
    return f"HTTP {response.status_code}: {message}"
