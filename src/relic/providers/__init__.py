"""Provider registry.

Adding a model is one file and one config line. Drop a module in this package
that calls `@register("name")`, then add `[providers.name]` to `relic.toml`.
The registry imports every module in the package on first use, so there is no
central list to keep in sync and no import to remember.
"""

from __future__ import annotations

import importlib
import pkgutil
from collections.abc import Callable
from typing import TYPE_CHECKING

from relic.providers.base import (
    CompletionRequest,
    CompletionResult,
    Provider,
    ProviderError,
    ProviderUnavailableError,
    Tool,
    validate_arguments,
)

if TYPE_CHECKING:
    from relic.config import Config, ProviderConfig

ProviderFactory = Callable[["ProviderConfig"], Provider]

_FACTORIES: dict[str, ProviderFactory] = {}
_DISCOVERED = False


def register(name: str) -> Callable[[ProviderFactory], ProviderFactory]:
    """Register a factory under `name`. Used as a decorator in each module."""

    def decorator(factory: ProviderFactory) -> ProviderFactory:
        _FACTORIES[name] = factory
        return factory

    return decorator


def _discover() -> None:
    """Import every sibling module once, so their @register calls run."""
    global _DISCOVERED
    if _DISCOVERED:
        return
    _DISCOVERED = True
    for module in pkgutil.iter_modules(__path__):
        if not module.name.startswith("_") and module.name != "base":
            importlib.import_module(f"{__name__}.{module.name}")


def registered_names() -> list[str]:
    """Every provider name the registry knows about."""
    _discover()
    return sorted(_FACTORIES)


def build(name: str, config: ProviderConfig | None = None) -> Provider:
    """Instantiate a provider by name.

    Raises:
        ProviderError: no provider is registered under that name.
    """
    _discover()
    factory = _FACTORIES.get(name)
    if factory is None:
        raise ProviderError(
            f"Unknown provider '{name}'. Registered: {', '.join(registered_names())}. "
            f"Add one by dropping a module in relic/providers/ that calls @register."
        )
    from relic.config import ProviderConfig as _ProviderConfig

    return factory(config or _ProviderConfig(name=name))


def build_from_config(name: str, config: Config) -> Provider:
    """Instantiate a provider using its `relic.toml` entry."""
    return build(name, config.provider(name))


def usable_providers(config: Config) -> list[str]:
    """Enabled providers that are also configured well enough to be called."""
    usable = []
    for name in config.enabled_providers():
        try:
            if build_from_config(name, config).available():
                usable.append(name)
        except ProviderError:
            continue
    return usable


__all__ = [
    "CompletionRequest",
    "CompletionResult",
    "Provider",
    "ProviderError",
    "ProviderUnavailableError",
    "Tool",
    "build",
    "build_from_config",
    "register",
    "registered_names",
    "usable_providers",
    "validate_arguments",
]
