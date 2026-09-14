"""The deterministic rewrites.

The important assertion is not that the output looks right, it is that the
output *behaves* the same. Each case executes the original and the rewritten
module and compares results, which is the same standard the agent holds a model
to at runtime.
"""

from __future__ import annotations

import textwrap
from typing import Any

import pytest

from relic.rewrites import refactor_source


def run(source: str, expression: str, **bindings: Any) -> Any:
    namespace: dict[str, Any] = dict(bindings)
    exec(compile(source, "<case>", "exec"), namespace)
    return eval(expression, namespace)


def assert_same_behaviour(source: str, *expressions: str) -> str:
    """Rewrite, then prove every expression returns what it did before."""
    result = refactor_source(source)
    assert result.applied, "expected at least one rewrite to fire"
    for expression in expressions:
        assert run(result.source, expression) == run(source, expression), expression
    return result.source


def test_sum_accumulation_becomes_sum() -> None:
    source = textwrap.dedent(
        """
        def total(items):
            result = 0
            for item in items:
                result = result + item
            return result
        """
    )
    rewritten = assert_same_behaviour(source, "total([1, 2, 3])", "total([])", "total([-5, 5])")
    assert "sum(items)" in rewritten


def test_augmented_accumulation_becomes_sum() -> None:
    source = textwrap.dedent(
        """
        def total(values):
            acc = 0
            for v in values:
                acc += v * 2
            return acc
        """
    )
    rewritten = assert_same_behaviour(source, "total([1, 2, 3])", "total([])")
    assert "sum((v * 2 for v in values))" in rewritten


def test_append_loop_becomes_a_comprehension() -> None:
    source = textwrap.dedent(
        """
        def doubled(data):
            out = []
            for d in data:
                out.append(d * 2)
            return out
        """
    )
    rewritten = assert_same_behaviour(source, "doubled([1, 2, 3])", "doubled([])")
    assert "[d * 2 for d in data]" in rewritten


def test_conditional_append_becomes_a_filtered_comprehension() -> None:
    source = textwrap.dedent(
        """
        def evens(data):
            out = []
            for d in data:
                if d % 2 == 0:
                    out.append(d)
            return out
        """
    )
    rewritten = assert_same_behaviour(source, "evens([1, 2, 3, 4])", "evens([])")
    assert "if d % 2 == 0" in rewritten


def test_branching_append_becomes_a_ternary_comprehension() -> None:
    source = textwrap.dedent(
        """
        def process(data):
            out = []
            for i in range(len(data)):
                if data[i] % 2 == 0:
                    out.append(data[i] * 2)
                else:
                    out.append(data[i])
            return out
        """
    )
    assert_same_behaviour(source, "process([1, 2, 3, 4])", "process([])")


def test_max_accumulation_becomes_max() -> None:
    source = textwrap.dedent(
        """
        def biggest(numbers):
            m = numbers[0]
            for n in numbers:
                if n > m:
                    m = n
            return m
        """
    )
    rewritten = assert_same_behaviour(source, "biggest([3, 9, 1])", "biggest([-4])")
    assert "max(numbers)" in rewritten


def test_min_accumulation_becomes_min() -> None:
    source = textwrap.dedent(
        """
        def smallest(values):
            m = values[0]
            for v in values:
                if v < m:
                    m = v
            return m
        """
    )
    rewritten = assert_same_behaviour(source, "smallest([3, 9, 1])")
    assert "min(values)" in rewritten


def test_a_nonzero_seed_blocks_the_accumulator_rewrite() -> None:
    """Folding this would silently drop the starting value."""
    source = textwrap.dedent(
        """
        def total(items):
            result = 100
            for item in items:
                result += item
            return result
        """
    )
    assert refactor_source(source).applied == ()


def test_a_loop_that_does_more_than_accumulate_is_left_alone() -> None:
    source = textwrap.dedent(
        """
        def total(items, log):
            result = 0
            for item in items:
                log.append(item)
                result += item
            return result
        """
    )
    assert refactor_source(source).applied == ()


def test_an_accumulator_that_reads_itself_is_left_alone() -> None:
    source = textwrap.dedent(
        """
        def compound(items):
            result = 0
            for item in items:
                result = result + result * item
            return result
        """
    )
    assert refactor_source(source).applied == ()


def test_an_extremum_over_a_different_sequence_is_left_alone() -> None:
    source = textwrap.dedent(
        """
        def biggest(numbers, others):
            m = numbers[0]
            for n in others:
                if n > m:
                    m = n
            return m
        """
    )
    assert refactor_source(source).applied == ()


def test_rewrites_reach_inside_methods() -> None:
    source = textwrap.dedent(
        """
        class Bag:
            def __init__(self, data):
                self.data = data
            def total(self):
                t = 0
                for x in self.data:
                    t += x
                return t
        """
    )
    rewritten = assert_same_behaviour(source, "Bag([1, 2, 3]).total()")
    assert "sum(self.data)" in rewritten


def test_unparseable_source_is_returned_untouched() -> None:
    result = refactor_source("def broken(:\n")
    assert result.applied == ()
    assert result.source == "def broken(:\n"


def test_source_with_nothing_to_fold_is_returned_untouched() -> None:
    source = "def add(a, b):\n    return a + b\n"
    result = refactor_source(source)
    assert result.applied == ()
    assert result.source == source


def test_the_naive_variant_drops_a_nonzero_seed_and_changes_behaviour() -> None:
    """This failure is deliberate: it is what the safety net has to catch."""
    source = textwrap.dedent(
        """
        def total(items):
            result = 100
            for item in items:
                result += item
            return result
        """
    )
    naive = refactor_source(source, naive=True)
    assert naive.applied == ("naive-sum",)
    assert run(source, "total([1, 2])") == 103
    assert run(naive.source, "total([1, 2])") == 3


def test_the_naive_variant_discards_statements_it_should_have_kept() -> None:
    source = textwrap.dedent(
        """
        def total(items, seen):
            result = 0
            for item in items:
                seen.append(item)
                result += item
            return result
        """
    )
    naive = refactor_source(source, naive=True)
    assert naive.applied == ("naive-sum",)
    seen_before: list[int] = []
    seen_after: list[int] = []
    assert run(source, "total([1, 2], seen)", seen=seen_before) == 3
    assert run(naive.source, "total([1, 2], seen)", seen=seen_after) == 3
    assert seen_before == [1, 2]
    assert seen_after == [], "the naive fold silently dropped the append"


@pytest.mark.parametrize("naive", [False, True])
def test_rewriting_always_produces_parseable_source(naive: bool) -> None:
    import ast

    source = textwrap.dedent(
        """
        def mixed(items):
            out = []
            total = 0
            for item in items:
                out.append(item)
            for item in items:
                total += item
            return out, total
        """
    )
    ast.parse(refactor_source(source, naive=naive).source)
