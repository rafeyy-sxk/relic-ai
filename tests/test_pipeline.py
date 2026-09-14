"""The four gates. Each test proves one of them refuses to let something past."""

from __future__ import annotations

import textwrap
from pathlib import Path
from typing import Any

import pytest

from relic.config import Config, GuardConfig, ProviderConfig
from relic.models import Outcome, Usage
from relic.pipeline import PipelineOptions, refactor_file
from relic.providers import build
from relic.providers.base import (
    CompletionRequest,
    CompletionResult,
    ProviderError,
)

REFACTORABLE = textwrap.dedent(
    """
    def total(items):
        result = 0
        for item in items:
            result = result + item
        return result


    def biggest(numbers):
        if not numbers:
            return None
        top = numbers[0]
        for n in numbers:
            if n > top:
                top = n
        return top
    """
).lstrip()


class ScriptedProvider:
    """A provider that returns exactly what a test tells it to."""

    def __init__(self, *, tests: str | None = None, refactor: str | None = None) -> None:
        self._tests = tests
        self._refactor = refactor
        self.calls: list[str] = []

    @property
    def name(self) -> str:
        return "scripted"

    @property
    def model(self) -> str:
        return "scripted-1"

    def available(self) -> bool:
        return True

    def complete(self, request: CompletionRequest) -> CompletionResult:
        self.calls.append(request.task)
        if request.task == "testgen":
            if self._tests is None:
                raise ProviderError("scripted failure during test generation")
            return CompletionResult(
                arguments={"code": self._tests, "test_count": 1},
                model=self.model,
                usage=Usage(prompt_tokens=10, completion_tokens=5),
            )
        if self._refactor is None:
            raise ProviderError("scripted failure during refactoring")
        return CompletionResult(
            arguments={"code": self._refactor, "summary": "scripted"},
            model=self.model,
            usage=Usage(prompt_tokens=20, completion_tokens=7),
        )


def make_config(tmp_path: Path, **guards: Any) -> Config:
    return Config(path=tmp_path / "relic.toml", guards=GuardConfig(**guards))


@pytest.fixture
def target(tmp_path: Path) -> Path:
    path = tmp_path / "legacy.py"
    path.write_text(REFACTORABLE, encoding="utf-8")
    return path


def mock_provider() -> Any:
    return build("mock", ProviderConfig(name="mock"))


def test_a_clean_run_rewrites_the_file_and_writes_the_suite(target: Path, tmp_path: Path) -> None:
    result = refactor_file(target, mock_provider(), make_config(tmp_path))

    assert result.outcome is Outcome.REFACTORED
    assert result.safety_net_passed is True
    assert result.verification_passed is True
    assert result.complexity_after < result.complexity_before
    assert "sum(items)" in target.read_text()
    assert (tmp_path / "test_legacy.py").is_file()


def test_a_dry_run_reaches_the_same_verdict_and_changes_nothing(
    target: Path, tmp_path: Path
) -> None:
    before = target.read_text()

    result = refactor_file(
        target, mock_provider(), make_config(tmp_path), options=PipelineOptions(dry_run=True)
    )

    assert result.outcome is Outcome.REFACTORED
    assert result.detail.startswith("dry run")
    assert target.read_text() == before
    assert not (tmp_path / "test_legacy.py").exists()


def test_gate_one_stops_a_suite_that_fails_on_the_original(target: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(tests="def test_wrong():\n    assert 1 == 2\n", refactor="x = 1\n")
    before = target.read_text()

    result = refactor_file(target, provider, make_config(tmp_path))

    assert result.outcome is Outcome.SKIPPED_SAFETY_NET
    assert "do not pass on the original" in result.detail
    assert provider.calls == ["testgen"], "the refactor must not even be attempted"
    assert target.read_text() == before


def test_gate_two_stops_a_suite_that_catches_nothing(target: Path, tmp_path: Path) -> None:
    """The suite passes on the original and protects nothing. This is the point."""
    provider = ScriptedProvider(tests="def test_nothing():\n    assert True\n", refactor="x = 1\n")
    before = target.read_text()

    result = refactor_file(target, provider, make_config(tmp_path))

    assert result.outcome is Outcome.SKIPPED_VACUOUS_TESTS
    assert result.safety_net_passed is True
    assert result.mutation is not None
    assert result.mutation.killed == 0
    assert "below min_mutation_score" in result.detail
    assert provider.calls == ["testgen"]
    assert target.read_text() == before


def test_gate_three_stops_a_refactor_that_changes_behaviour(target: Path, tmp_path: Path) -> None:
    """mock-naive drops a starting value. The safety net has to notice."""
    source = textwrap.dedent(
        """
        def total(items):
            result = 100
            for item in items:
                result += item
            return result
        """
    ).lstrip()
    target.write_text(source, encoding="utf-8")
    naive = build("mock-naive", ProviderConfig(name="mock-naive"))

    result = refactor_file(target, naive, make_config(tmp_path, min_mutation_score=0.1))

    assert result.outcome is Outcome.SKIPPED_VERIFICATION
    assert result.safety_net_passed is True
    assert "failed on the refactored file" in result.detail
    assert "verification_output" in result.evidence
    assert target.read_text() == source


def test_gate_four_stops_a_rewrite_that_improves_nothing(target: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(tests=_real_suite(target), refactor=REFACTORABLE)
    before = target.read_text()

    result = refactor_file(target, provider, make_config(tmp_path))

    assert result.outcome is Outcome.SKIPPED_NO_IMPROVEMENT
    assert result.verification_passed is True
    assert "complexity did not drop" in result.detail
    assert target.read_text() == before


def test_gate_four_can_be_switched_off(target: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(tests=_real_suite(target), refactor=REFACTORABLE)

    result = refactor_file(target, provider, make_config(tmp_path, require_complexity_drop=False))

    assert result.outcome is Outcome.REFACTORED


def test_unparseable_refactored_source_is_a_skip_not_a_write(target: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(tests=_real_suite(target), refactor="def broken(:\n")
    before = target.read_text()

    result = refactor_file(target, provider, make_config(tmp_path))

    assert result.outcome is Outcome.SKIPPED_VERIFICATION
    assert result.detail == "the refactored source does not parse"
    assert target.read_text() == before


def test_a_provider_failure_during_test_generation_is_an_error(
    target: Path, tmp_path: Path
) -> None:
    result = refactor_file(target, ScriptedProvider(tests=None), make_config(tmp_path))
    assert result.outcome is Outcome.ERROR
    assert "test generation failed" in result.detail


def test_a_provider_failure_during_refactoring_is_an_error(target: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(tests=_real_suite(target), refactor=None)
    result = refactor_file(target, provider, make_config(tmp_path))
    assert result.outcome is Outcome.ERROR
    assert "refactoring failed" in result.detail
    assert result.safety_net_passed is True


def test_a_missing_file_is_an_error_not_a_crash(tmp_path: Path) -> None:
    result = refactor_file(tmp_path / "gone.py", mock_provider(), make_config(tmp_path))
    assert result.outcome is Outcome.ERROR
    assert "could not read" in result.detail


def test_an_unparseable_target_is_an_error(tmp_path: Path) -> None:
    path = tmp_path / "broken.py"
    path.write_text("def nope(:\n", encoding="utf-8")
    result = refactor_file(path, mock_provider(), make_config(tmp_path))
    assert result.outcome is Outcome.ERROR
    assert result.detail == "the file does not parse"


def test_token_usage_from_both_calls_is_accumulated(target: Path, tmp_path: Path) -> None:
    provider = ScriptedProvider(tests=_real_suite(target), refactor=REFACTORABLE)
    result = refactor_file(target, provider, make_config(tmp_path, require_complexity_drop=False))
    assert result.usage.prompt_tokens == 30
    assert result.usage.completion_tokens == 12
    assert result.usage.total_tokens == 42


def _real_suite(target: Path) -> str:
    """A suite that genuinely covers the target, built the same way mock does."""
    from relic.characterize import observe, plan_calls, render_tests

    source = target.read_text(encoding="utf-8")
    return render_tests(target.stem, observe(target, plan_calls(source)))


def test_an_unexpected_failure_becomes_a_verdict_rather_than_an_exception(
    legacy_module: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`watch` runs this in a loop with no handler, so an escape costs the run.

    Not one file: every remaining file, the ledger's finish, and the summary.
    """

    def explode(*args: object, **kwargs: object) -> None:
        raise RuntimeError("something nobody predicted")

    monkeypatch.setattr("relic.pipeline.measure_source", explode)

    result = refactor_file(
        legacy_module,
        build("mock", ProviderConfig(name="mock")),
        Config(path=legacy_module.parent / "relic.toml"),
    )

    assert result.outcome is Outcome.ERROR
    assert "unexpected failure: RuntimeError: something nobody predicted" in result.detail
    assert result.provider == "mock"
