"""The offline providers, which are what make the suite runnable with no keys."""

from __future__ import annotations

import ast

import pytest

from relic.characterize import count_tests
from relic.config import ProviderConfig
from relic.prompts import REFACTOR_TOOL, TESTGEN_TOOL, build_request
from relic.providers import build
from relic.providers.base import CompletionRequest, ProviderError, Tool


def test_mock_is_always_available_because_it_needs_nothing() -> None:
    provider = build("mock", ProviderConfig(name="mock"))
    assert provider.available() is True
    assert provider.model == "deterministic-rewrites"


def test_mock_generates_a_runnable_suite_from_real_execution(legacy_source: str) -> None:
    provider = build("mock", ProviderConfig(name="mock"))
    result = provider.complete(build_request("testgen", legacy_source, "legacy"))
    code = result.text("code")
    ast.parse(code)
    assert count_tests(code) >= 4
    assert "calculate_total" in code


def test_mock_refactors_and_names_the_rewrites_it_applied(legacy_source: str) -> None:
    provider = build("mock", ProviderConfig(name="mock"))
    result = provider.complete(build_request("refactor", legacy_source, "legacy"))
    assert "sum(items)" in result.text("code")
    assert "sum-accumulator" in result.text("summary")


def test_mock_reports_when_nothing_matched() -> None:
    provider = build("mock", ProviderConfig(name="mock"))
    result = provider.complete(build_request("refactor", "def f(a, b):\n    return a + b\n", "m"))
    assert result.text("summary") == "No rewrite matched."


def test_offline_providers_report_zero_tokens_rather_than_inventing_them(
    legacy_source: str,
) -> None:
    provider = build("mock", ProviderConfig(name="mock"))
    result = provider.complete(build_request("refactor", legacy_source, "legacy"))
    assert result.usage.total_tokens == 0


def test_mock_naive_produces_different_source_than_mock() -> None:
    source = "def total(items):\n    result = 100\n    for item in items:\n        result += item\n    return result\n"  # noqa: E501
    good = build("mock", ProviderConfig(name="mock")).complete(
        build_request("refactor", source, "m")
    )
    naive = build("mock-naive", ProviderConfig(name="mock-naive")).complete(
        build_request("refactor", source, "m")
    )
    assert good.text("code") == source
    assert "sum(items)" in naive.text("code")
    assert naive.model == "naive-rewrites"


def test_an_unknown_task_is_rejected() -> None:
    provider = build("mock", ProviderConfig(name="mock"))
    request = CompletionRequest(
        task="explain",  # type: ignore[arg-type]
        system="",
        user="",
        tool=Tool(name="x", description="", parameters={}),
    )
    with pytest.raises(ProviderError, match="does not handle task"):
        provider.complete(request)


def test_both_task_tools_declare_only_arguments_the_pipeline_reads() -> None:
    """Every optional field in a tool schema is a way for a weaker model to fail."""
    assert REFACTOR_TOOL.required_keys() == ("code", "summary")
    assert TESTGEN_TOOL.required_keys() == ("code",)
    assert set(TESTGEN_TOOL.parameters["properties"]) == {"code"}
    assert set(REFACTOR_TOOL.parameters["properties"]) == {"code", "summary"}
