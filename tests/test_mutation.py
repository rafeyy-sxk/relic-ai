"""The mutation guard, which is what makes the safety net worth trusting."""

from __future__ import annotations

import textwrap
from pathlib import Path

from relic.characterize import observe, plan_calls, render_tests
from relic.models import MutationReport
from relic.mutation import DEFAULT_MAX_MUTANTS, OPERATORS, evaluate, generate_mutants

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


SPREAD_SOURCE = textwrap.dedent(
    """
    def first(n):
        return n + 1


    def second(n):
        return n + 2


    def third(n):
        return n + 3


    def fourth(n):
        return n + 4


    def fifth(n):
        return n + 5


    def sixth(n):
        return n + 6


    def seventh(n):
        return n + 7


    def eighth(n):
        return n + 8
    """
).lstrip()


def _symbols_touched(source: str, limit: int) -> set[str]:
    """Which top-level definitions actually received a planted defect."""
    import ast

    original = {
        node.name: ast.unparse(node)
        for node in ast.parse(source).body
        if isinstance(node, ast.FunctionDef)
    }
    touched = set()
    for mutant in generate_mutants(source, limit=limit):
        changed = {
            node.name: ast.unparse(node)
            for node in ast.parse(mutant.source).body
            if isinstance(node, ast.FunctionDef)
        }
        touched |= {name for name, body in original.items() if changed.get(name) != body}
    return touched


def test_a_capped_run_reaches_the_bottom_of_the_file_and_not_only_the_top() -> None:
    """The cap used to take ordinals 0, 1, 2 of each operator, which is the top.

    Eight functions, sixteen sites (`n + k` is an arithmetic site and a constant
    site), and the default budget of twelve. Taking each operator's first six
    ordinals stops at the sixth function and certifies the suite against
    three-quarters of the file. Spreading them reaches the last one.
    """
    touched = _symbols_touched(SPREAD_SOURCE, limit=DEFAULT_MAX_MUTANTS)
    assert "first" in touched, touched
    assert "eighth" in touched, touched
    assert len(touched) >= 7, touched


def test_every_operator_that_has_a_site_still_gets_one_under_the_cap() -> None:
    """Spreading must not cost operator coverage: both guarantees hold at once."""
    mutants = generate_mutants(SOURCE, limit=DEFAULT_MAX_MUTANTS)
    assert {m.operator for m in mutants} == set(OPERATORS)


def test_a_mutant_identical_to_the_original_is_never_reported_as_a_survivor() -> None:
    """`value + 1` is a no-op past 2**53, and the result was filed as a survivor."""
    source = "EPSILON = 1e+300\n\n\ndef scale(x):\n    return x * EPSILON\n"
    import ast

    baseline = ast.unparse(ast.parse(source))
    mutants = generate_mutants(source, limit=12)
    assert mutants, "control: this source does have mutable sites"
    assert all(ast.unparse(ast.parse(m.source)) != baseline for m in mutants)


def test_a_mutant_whose_run_hangs_is_not_counted_as_killed() -> None:
    """A hang is a mutant the suite provably never judged. It is not a kill."""
    source = "def countdown(n):\n    while n > 0:\n        n = n - 1\n    return n\n"
    suite = "from subject import countdown\n\n\ndef test_zero():\n    assert countdown(3) == 0\n"
    report = evaluate("subject", source, suite, limit=12, timeout=2)

    assert report.timed_out >= 1, "Sub -> Add makes that loop run forever"
    assert report.total == len(generate_mutants(source, limit=12)) - report.timed_out
    assert "timed out and were not judged" in report.summary
    assert report.killed <= report.total


def test_a_score_needs_a_sample_and_not_one_surviving_mutant() -> None:
    """Excluding timeouts from the score opens the door the other way.

    Eleven of twelve hanging and the twelfth killed is 100% on a sample of one,
    which clears any threshold — the same "certifies a suite against too
    little" failure the site plan exists to prevent, arrived at by timeout.
    """
    thin = MutationReport(total=1, killed=1, timed_out=11)
    assert thin.judged_enough is False
    assert thin.score == 0.0
    assert "too few were judged to score" in thin.summary

    half = MutationReport(total=6, killed=6, timed_out=6)
    assert half.judged_enough is True
    assert half.score == 1.0

    clean = MutationReport(total=12, killed=9)
    assert clean.score == 0.75
    assert "timed out" not in clean.summary
