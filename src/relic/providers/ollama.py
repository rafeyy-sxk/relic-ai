"""Ollama: open-weight models running locally, no key and no network egress.

Ollama serves an OpenAI-compatible endpoint at /v1, so it reuses the same
transport. Tool support depends on the model you pull: qwen2.5-coder and
llama3.1 handle it, smaller instruct-only models may not.
"""

from __future__ import annotations

import os

from relic.config import ProviderConfig
from relic.providers import register
from relic.providers.base import Provider
from relic.providers.openai_compat import OpenAICompatibleProvider

DEFAULT_BASE_URL = "http://localhost:11434/v1"
DEFAULT_MODEL = "qwen2.5-coder"


@register("ollama")
def build_ollama(config: ProviderConfig) -> Provider:
    return OpenAICompatibleProvider(
        name="ollama",
        base_url=config.base_url or os.environ.get("OLLAMA_BASE_URL", "") or DEFAULT_BASE_URL,
        model=config.model or os.environ.get("OLLAMA_MODEL", "") or DEFAULT_MODEL,
        requires_key=False,
    )
