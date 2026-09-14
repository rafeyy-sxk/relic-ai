"""Offline providers that need no key, no network and no luck.

`mock` runs the deterministic engine: characterization tests come from actually
executing the module and recording what it returned, and refactors come from
AST rewrites that fold recognised legacy loop shapes into builtins. It makes
the whole pipeline runnable and testable with nothing installed but Relic, and
it is the baseline every hosted model is scored against.

`mock-naive` is the same engine with two safety preconditions removed. It
produces code that looks fine and is not, which is how the mutation guard, the
verification gate and the auto-disable path get exercised against a provider
that genuinely fails rather than a mocked-out one.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from relic.characterize import count_tests, observe, plan_calls, render_tests
from relic.config import ProviderConfig
from relic.models import Usage
from relic.providers import register
from relic.providers.base import (
    CompletionRequest,
    CompletionResult,
    Provider,
    ProviderError,
)
from relic.rewrites import refactor_source

MODULE_NAME = "subject"


class MockProvider:
    """A deterministic stand-in for a model, driven by AST analysis."""

    def __init__(self, *, name: str = "mock", naive: bool = False) -> None:
        self._name = name
        self._naive = naive

    @property
    def name(self) -> str:
        return self._name

    @property
    def model(self) -> str:
        return "naive-rewrites" if self._naive else "deterministic-rewrites"

    def available(self) -> bool:
        """Always true. That is the point of an offline provider."""
        return True

    def complete(self, request: CompletionRequest) -> CompletionResult:
        if request.task == "testgen":
            return self._generate_tests(request)
        if request.task == "refactor":
            return self._refactor(request)
        raise ProviderError(f"{self._name} does not handle task '{request.task}'.")

    def _generate_tests(self, request: CompletionRequest) -> CompletionResult:
        plans = plan_calls(request.source)
        module_name = request.module_name or MODULE_NAME
        with tempfile.TemporaryDirectory(prefix="relic-mock-") as tmp:
            module_path = Path(tmp) / f"{module_name}.py"
            module_path.write_text(request.source, encoding="utf-8")
            observations = observe(module_path, plans)
        code = render_tests(module_name, observations)
        return CompletionResult(
            arguments={"code": code, "test_count": count_tests(code)},
            model=self.model,
            usage=Usage(),
        )

    def _refactor(self, request: CompletionRequest) -> CompletionResult:
        result = refactor_source(request.source, naive=self._naive)
        summary = (
            f"Applied: {', '.join(result.applied)}" if result.applied else "No rewrite matched."
        )
        return CompletionResult(
            arguments={"code": result.source, "summary": summary},
            model=self.model,
            usage=Usage(),
        )


@register("mock")
def build_mock(config: ProviderConfig) -> Provider:
    del config
    return MockProvider()


@register("mock-naive")
def build_mock_naive(config: ProviderConfig) -> Provider:
    del config
    return MockProvider(name="mock-naive", naive=True)
