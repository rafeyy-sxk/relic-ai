"""The registry is what makes 'one file plus one config line' true."""

from __future__ import annotations

import pytest

from relic.config import Config, ProviderConfig
from relic.providers import (
    ProviderError,
    build,
    build_from_config,
    registered_names,
    usable_providers,
)


def test_every_shipped_provider_is_discovered_without_a_central_list() -> None:
    names = registered_names()
    assert {"groq", "anthropic", "openai", "ollama", "mock", "mock-naive"} <= set(names)


def test_unknown_provider_names_the_registered_ones() -> None:
    with pytest.raises(ProviderError, match="Unknown provider 'nope'"):
        build("nope")


def test_config_model_overrides_the_module_default() -> None:
    provider = build("groq", ProviderConfig(name="groq", model="qwen/qwen3.8-27b"))
    assert provider.model == "qwen/qwen3.8-27b"


def test_usable_providers_excludes_hosted_ones_without_a_key() -> None:
    config = Config(
        path=__import__("pathlib").Path("relic.toml"),
        providers={
            "groq": ProviderConfig(name="groq"),
            "mock": ProviderConfig(name="mock"),
            "openai": ProviderConfig(name="openai", enabled=False),
        },
    )
    assert usable_providers(config) == ["mock"]


def test_disabled_providers_are_not_enabled() -> None:
    config = Config(
        path=__import__("pathlib").Path("relic.toml"),
        providers={"mock": ProviderConfig(name="mock", enabled=False)},
    )
    assert config.enabled_providers() == []
    assert build_from_config("mock", config).available() is True
