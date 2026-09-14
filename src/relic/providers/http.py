"""One HTTP transport, shared by every hosted provider.

Retrying and rate limits are not per-vendor problems, and having them live in
one adapter meant the README's "rate limits are handled by reading the server"
was true of Groq and OpenAI and false of Claude — where the first 429 lost the
file and the tokens already spent on it, with an error that did not say why.

Servers say when to come back, in two ways. `Retry-After` is the standard one;
the `x-ratelimit-reset-*` pair is what Groq sends alongside a 429, in Go
duration form ("39.667s", "25m55.199s").
"""

from __future__ import annotations

import re
import time
from typing import Any

import httpx

from relic.logging_setup import get_logger
from relic.providers.base import ProviderError, ProviderUnavailableError

logger = get_logger(__name__)

MAX_ATTEMPTS = 4
BACKOFF_SECONDS = 2.0
# A rate-limit window is a minute, so waiting slightly longer than one is the
# most a single retry ever needs.
MAX_BACKOFF_SECONDS = 65.0
REQUEST_TIMEOUT_SECONDS = 120.0

RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})
KEY_REJECTED_STATUS = frozenset({401, 403})
RETRY_HEADERS = ("retry-after", "x-ratelimit-reset-tokens", "x-ratelimit-reset-requests")

_DURATION_PATTERN = re.compile(r"(\d+(?:\.\d+)?)(h|ms|m|s)")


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
    for header in RETRY_HEADERS:
        value = response.headers.get(header)
        seconds = parse_duration(value) if value else None
        if seconds is not None and seconds > 0:
            # A second of slack, because the window closes on the server clock.
            return min(seconds + 1.0, MAX_BACKOFF_SECONDS)
    return min(BACKOFF_SECONDS * attempt, MAX_BACKOFF_SECONDS)


def describe(response: httpx.Response) -> str:
    """A short, safe description of a failed response. Never echoes headers."""
    try:
        payload = response.json()
        detail = payload.get("error", payload)
        message = detail.get("message") if isinstance(detail, dict) else str(detail)
    except (ValueError, AttributeError):
        message = response.text[:200]
    return f"HTTP {response.status_code}: {message}"


def _wait(provider: str, delay: float, attempt: int, reason: str) -> None:
    logger.warning(
        "provider retry",
        extra={
            "provider": provider,
            "attempt": attempt,
            "sleep_s": round(delay, 1),
            "status": reason,
        },
    )
    time.sleep(delay)


def post_json(
    *,
    provider: str,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any],
    client: httpx.Client | None = None,
    credential_hint: str = "your credentials",
) -> dict[str, Any]:
    """POST `payload`, retrying what is worth retrying, and return the body.

    Raises:
        ProviderUnavailableError: the server rejected the credential.
        ProviderError: the call failed, or kept failing.
    """
    session = client or httpx.Client(timeout=REQUEST_TIMEOUT_SECONDS)
    owns_client = client is None
    last_error = ""
    try:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            # A dropped connection is retried like a 503. An unattended run of
            # any length will meet one, and losing a file to it wastes the
            # tokens already spent on that file.
            try:
                response = session.post(url, headers=headers, json=payload)
            except httpx.HTTPError as exc:
                last_error = f"transport error: {exc}"
                if attempt == MAX_ATTEMPTS:
                    raise ProviderError(
                        f"{provider} {last_error} after {MAX_ATTEMPTS} attempts"
                    ) from exc
                _wait(provider, BACKOFF_SECONDS * attempt, attempt, last_error)
                continue

            if response.status_code == httpx.codes.OK:
                parsed: dict[str, Any] = response.json()
                return parsed
            last_error = describe(response)
            if response.status_code in KEY_REJECTED_STATUS:
                raise ProviderUnavailableError(
                    f"{provider} rejected the key ({response.status_code}). "
                    f"Check {credential_hint}. {last_error}"
                )
            if response.status_code not in RETRYABLE_STATUS or attempt == MAX_ATTEMPTS:
                raise ProviderError(f"{provider} call failed: {last_error}")
            _wait(provider, retry_delay(response, attempt), attempt, last_error)
    finally:
        if owns_client:
            session.close()
    raise ProviderError(f"{provider} call failed after {MAX_ATTEMPTS} attempts: {last_error}")
