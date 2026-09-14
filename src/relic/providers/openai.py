"""OpenAI's own API. Same wire format as Groq, different host and key."""

from __future__ import annotations

import os

from relic.config import ProviderConfig
from relic.providers import register
from relic.providers.base import Provider
from relic.providers.openai_compat import OpenAICompatibleProvider

DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"
API_KEY_ENV = "OPENAI_API_KEY"


@register("openai")
def build_openai(config: ProviderConfig) -> Provider:
    return OpenAICompatibleProvider(
        name="openai",
        base_url=config.base_url or os.environ.get("OPENAI_BASE_URL", "") or DEFAULT_BASE_URL,
        model=config.model or os.environ.get("OPENAI_MODEL", "") or DEFAULT_MODEL,
        api_key_env=API_KEY_ENV,
    )
