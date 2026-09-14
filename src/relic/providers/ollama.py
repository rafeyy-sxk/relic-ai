"""Ollama: open-weight models running locally, no key and no network egress.

Ollama serves an OpenAI-compatible endpoint at /v1, so it reuses the shared
adapter — but its compatibility layer is not the whole API, and two of the
fields Relic sends are not in it. Read from https://docs.ollama.com/openai on
2026-09-14:

- `tool_choice` is listed under "not supported", alongside `logit_bias`,
  `user`, `n` and `logprobs`. So the forced tool call, which is the design's
  own guarantee everywhere else, is a request here. A model that answers in
  prose loses the file, and the error says that is what happened.
- the supported cap is `max_tokens`. `max_completion_tokens`, which OpenAI and
  Groq read, is not listed, so sending it meant the 8000-token ceiling was
  silently dropped and generation was capped by the server default instead —
  which truncates into the "raise max_tokens" error path.

Tool support also depends on the model you pull: qwen2.5-coder and llama3.1
handle it, smaller instruct-only models may not.
"""

from __future__ import annotations

import os

from relic.config import ProviderConfig
from relic.providers import register
from relic.providers.base import Provider
from relic.providers.openai_compat import MAX_TOKENS, OpenAICompatibleProvider

DEFAULT_BASE_URL = "http://localhost:11434/v1"
DEFAULT_MODEL = "qwen2.5-coder"


@register("ollama")
def build_ollama(config: ProviderConfig) -> Provider:
    return OpenAICompatibleProvider(
        name="ollama",
        base_url=config.base_url or os.environ.get("OLLAMA_BASE_URL", "") or DEFAULT_BASE_URL,
        model=config.model or os.environ.get("OLLAMA_MODEL", "") or DEFAULT_MODEL,
        requires_key=False,
        supports_tool_choice=False,
        token_limit_field=MAX_TOKENS,
    )
