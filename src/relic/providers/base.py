"""The provider contract.

Every model Relic can drive implements one small protocol. Two design choices
matter here.

**Results arrive as tool-call arguments, not as prose.** The old approach asked
for a fenced code block and split the reply on triple backticks, which breaks
the moment a model adds a preamble, nests a fence in a docstring, or returns
two blocks. Each task defines a JSON schema and the model is required to call
that function, so the transport hands back a typed object.

**The request carries the raw source as well as the prompt.** Hosted models use
`system` and `user`. Offline providers ignore the prose and work directly on
`source`, which is how the `mock` provider runs the same pipeline with no key
and no network.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from relic.models import Usage

Task = Literal["testgen", "refactor"]


class ProviderError(RuntimeError):
    """A provider could not produce a usable result."""


class ProviderUnavailableError(ProviderError):
    """A provider is not configured, e.g. its API key is absent."""


@dataclass(frozen=True)
class Tool:
    """A function the model is required to call, as a JSON schema."""

    name: str
    description: str
    parameters: dict[str, Any]

    def to_openai(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }

    def to_anthropic(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.parameters,
        }

    def required_keys(self) -> tuple[str, ...]:
        required = self.parameters.get("required", [])
        return tuple(str(key) for key in required) if isinstance(required, list) else ()


@dataclass(frozen=True)
class CompletionRequest:
    """One unit of work for a provider."""

    task: Task
    system: str
    user: str
    tool: Tool
    source: str = ""
    module_name: str = ""
    temperature: float = 0.1
    max_tokens: int = 8000


@dataclass(frozen=True)
class CompletionResult:
    """What a provider returned, with the token spend it cost."""

    arguments: dict[str, Any]
    model: str
    usage: Usage = field(default_factory=Usage)

    def text(self, key: str) -> str:
        """Read one argument as a string, rejecting an absent or empty value."""
        value = self.arguments.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ProviderError(
                f"Model returned no usable '{key}' argument. "
                f"Got keys: {sorted(self.arguments)}. "
                f"Try a different model, or raise max_tokens if the reply was truncated."
            )
        return value


@runtime_checkable
class Provider(Protocol):
    """What Relic needs from a model to be able to use it."""

    @property
    def name(self) -> str:
        """Registry name, matching the `[providers.<name>]` config table."""

    @property
    def model(self) -> str:
        """The exact model id this instance will send."""

    def available(self) -> bool:
        """True when this provider is configured well enough to be called."""
        ...

    def complete(self, request: CompletionRequest) -> CompletionResult:
        """Run one request.

        Raises:
            ProviderUnavailableError: the provider is not configured.
            ProviderError: the call failed or returned nothing usable.
        """
        ...


def validate_arguments(tool: Tool, arguments: dict[str, Any]) -> None:
    """Check the model supplied every key its tool schema declared required."""
    missing = [key for key in tool.required_keys() if key not in arguments]
    if missing:
        raise ProviderError(
            f"Model called '{tool.name}' without required argument(s): {', '.join(missing)}"
        )
