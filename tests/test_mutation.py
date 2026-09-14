"""The mutation guard, which is what makes the safety net worth trusting."""

from __future__ import annotations

import textwrap
from pathlib import Path

from relic.characterize import observe, plan_calls, render_tests
from relic.models import MutationReport
from relic.mutation import OPERATORS, evaluate, generate_mutants

SOURCE = textwrap.dedent(
    """
    def grade(score, bonus):
        total = score + 1
        if total > 90 and bonus:
            return "A"
        if total > 80 or False:
            return "B"
        return "C"
    """
)


def test_every_operator_can_find_a_site() -> None:
    operators = {m.operator for m in generate_mutants(SOURCE, limit=40)}
    assert operators == set(OPERATORS)


def test_each_mutant_changes_exactly_one_thing() -> None:
    mutants = generate_mutants(SOURCE, limit=40)
    assert len({m.source for m in mutants}) == len(mutants)
    for mutant in mutants:
        assert mutant.source != SOURCE
        assert "->" in mutant.description


def test_mutants_stay_parseable() -> None:
    import ast

    for mutant in generate_mutants(SOURCE, limit=40):
        ast.parse(mutant.source)


def test_the_limit_is_respected_and_spreads_across_operators() -> None:
    mutants = generate_mutants(SOURCE, limit=5)
    assert len(mutants) == 5
    assert len({m.operator for m in mutants}) >= 4


def test_generation_is_deterministic() -> None:
    first = [m.description for m in generate_mutants(SOURCE, limit=10)]
    second = [m.description for m in generate_mutants(SOURCE, limit=10)]
    assert first == second


def test_source_with_nothing_to_mutate_yields_no_mutants() -> None:
    assert generate_mutants("def f(a, b):\n    return a\n") == []


def test_unparseable_source_yields_no_mutants() -> None:
    assert generate_mutants("def broken(:\n") == []


def test_a_real_characterization_suite_kills_most_mutants(
    tmp_path: Path, legacy_source: str
) -> None:
    module = tmp_path / "legacy.py"
    module.write_text(legacy_source, encoding="utf-8")
    suite = render_tests("legacy", observe(module, plan_calls(legacy_source)))

    report = evaluate("legacy", legacy_source, suite, limit=8)

    assert report.total == 8
    assert report.score >= 0.7, report.survivors


def test_a_vacuous_suite_kills_nothing_and_is_caught(legacy_source: str) -> None:
    """This is the failure the guard exists to detect."""
    report = evaluate("legacy", legacy_source, "def test_nothing():\n    assert True\n", limit=6)

    assert report.total == 6
    assert report.killed == 0
    assert report.score == 0.0
    assert len(report.survivors) > 0


def test_no_mutants_means_no_evidence_rather_than_a_perfect_score() -> None:
    report = evaluate("trivial", "def f(a, b):\n    return a\n", "def test_x():\n    assert True\n")
    assert report.total == 0
    assert report.score == 0.0


def test_survivors_are_capped_so_the_ledger_stays_readable(legacy_source: str) -> None:
    report = evaluate("legacy", legacy_source, "def test_nothing():\n    assert True\n", limit=12)
    assert len(report.survivors) <= 5


def test_a_report_round_trips_through_its_dict_form() -> None:
    report = MutationReport(total=10, killed=7, survivors=("comparison: Lt -> GtE",))
    data = report.to_dict()
    assert data["score"] == 0.7
    assert data["survivors"] == ["comparison: Lt -> GtE"]
    assert report.summary == "7/10 mutants killed (70%)"
