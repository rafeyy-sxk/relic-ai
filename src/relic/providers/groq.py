"""Groq: open-weight models (gpt-oss, qwen) behind an OpenAI-compatible API.

This is Relic's default hosted provider. Model ids here are a snapshot of what
the account used for the committed scorecard could serve on 2026-09-14; ask
`GET /models` what yours can serve before pinning one.
"""

from __future__ import annotations

import os

from relic.config import ProviderConfig
from relic.providers import register
from relic.providers.base import Provider
from relic.providers.openai_compat import OpenAICompatibleProvider

DEFAULT_BASE_URL = "https://api.groq.com/openai/v1"
DEFAULT_MODEL = "openai/gpt-oss-120b"
API_KEY_ENV = "GROQ_API_KEY"


@register("groq")
def build_groq(config: ProviderConfig) -> Provider:
    return OpenAICompatibleProvider(
        name="groq",
        base_url=config.base_url or os.environ.get("GROQ_BASE_URL", "") or DEFAULT_BASE_URL,
        model=config.model or os.environ.get("GROQ_MODEL", "") or DEFAULT_MODEL,
        api_key_env=API_KEY_ENV,
    )
