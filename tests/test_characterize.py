"""Synthesising characterization tests without a model."""

from __future__ import annotations

import textwrap
from pathlib import Path

from relic.characterize import (
    ArgumentSampler,
    boundaries,
    count_tests,
    observe,
    plan_calls,
    render_tests,
)


def write(tmp_path: Path, name: str, source: str) -> Path:
    path = tmp_path / f"{name}.py"
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def test_argument_samples_follow_parameter_names() -> None:
    sampler = ArgumentSampler()
    assert sampler.for_parameter("numbers", 0) == "[1, 2, 3, 4]"
    assert sampler.for_parameter("items", 2) == "[]"
    assert sampler.for_parameter("name", 0) == "'sample text'"
    assert sampler.for_parameter("enabled", 1) == "False"
    assert sampler.for_parameter("counts", 0) == "{'a': 1, 'b': 2}"
    assert sampler.for_parameter("depth", 0) == "3"


def test_comparison_constants_are_read_out_of_the_module() -> None:
    source = (
        "LIMIT = 40\n\n"
        "def check(hours):\n"
        "    if hours > LIMIT:\n"
        "        return 'over'\n"
        "    if hours < 7:\n"
        "        return 'under'\n"
        "    return 'ok'\n"
    )
    assert boundaries(source) == [40, 7]


def test_samples_land_on_both_sides_of_a_threshold() -> None:
    """Fixed values never cross a branch the module actually has."""
    source = "LIMIT = 40\n\ndef check(amount):\n    return amount > LIMIT\n"
    sampler = ArgumentSampler(source)
    values = [sampler.for_parameter("amount", v) for v in range(sampler.variants)]
    assert "39" in values, "just below the threshold"
    assert "3" in values, "well below it"
    assert any(int(v) > 40 for v in values), "and one above it"


def test_boundaries_of_unparseable_source_are_empty() -> None:
    assert boundaries("def broken(:\n") == []


def test_a_module_with_no_comparisons_falls_back_to_plain_values() -> None:
    sampler = ArgumentSampler("def add(a, b):\n    return a + b\n")
    assert sampler.for_parameter("depth", 0) == "3"
    assert sampler.boundaries == []


def test_a_plural_time_unit_is_a_number_not_a_list() -> None:
    """`hours` in `base_pay(hours, rate)` is a quantity, despite the s."""
    sampler = ArgumentSampler()
    assert sampler.for_parameter("hours", 0) == "3"
    assert sampler.for_parameter("entries", 0) == "[1, 2, 3, 4]"


def test_one_text_sample_carries_a_separator() -> None:
    sampler = ArgumentSampler()
    values = [sampler.for_parameter("line", v) for v in range(sampler.variants)]
    assert any(":" in v for v in values), "splitting on a missing delimiter is a common branch"


def test_every_public_function_gets_a_case_per_variant() -> None:
    plans = plan_calls("def a(x):\n    return x\n\ndef b(y):\n    return y\n")
    assert len(plans) == 10
    assert {p.label for p in plans} >= {"a_case1", "a_case5", "b_case2"}


def test_private_symbols_are_skipped() -> None:
    plans = plan_calls("def _hidden(x):\n    return x\n\nclass _Secret:\n    pass\n")
    assert plans == []


def test_classes_are_constructed_and_driven() -> None:
    plans = plan_calls(
        textwrap.dedent(
            """
            class Bag:
                def __init__(self, name):
                    self.name = name
                    self.data = []
                def add(self, value):
                    self.data.append(value)
                def total(self):
                    return sum(self.data)
            """
        )
    )
    labels = {p.label for p in plans}
    assert labels >= {"bag_add_case1", "bag_total_case1", "bag_total_case5"}
    assert "subject = Bag('sample text')" in plans[0].setup
    assert "subject.add(3)" in plans[0].setup


def test_observations_record_what_actually_happened(tmp_path: Path) -> None:
    module = write(tmp_path, "sample", "def double(n):\n    return n * 2\n")
    observations = observe(module, plan_calls(module.read_text()))
    by_label = {o.label: o for o in observations}
    assert by_label["double_case1"].mode == "literal"
    assert by_label["double_case1"].value == "6"
    assert by_label["double_case2"].value == "14"
    assert by_label["double_case3"].value == "0"


def test_a_raising_call_is_recorded_as_a_raises_test(tmp_path: Path) -> None:
    module = write(tmp_path, "boom", "def divide(n):\n    return 10 / n\n")
    observations = observe(module, plan_calls(module.read_text()))
    third = next(o for o in observations if o.label == "divide_case3")
    assert third.mode == "raises"
    assert third.value == "ZeroDivisionError"


def test_floats_are_pinned_with_approx(tmp_path: Path) -> None:
    module = write(tmp_path, "ratio", "def half(n):\n    return n / 2\n")
    observations = observe(module, plan_calls(module.read_text()))
    rendered = render_tests("ratio", observations)
    assert "pytest.approx(1.5)" in rendered


def test_a_non_literal_result_falls_back_to_matching_its_repr(tmp_path: Path) -> None:
    module = write(
        tmp_path,
        "obj",
        "class Token:\n"
        "    def __repr__(self):\n"
        "        return '<Token>'\n"
        "\n"
        "def make(n):\n"
        "    return Token()\n",
    )
    observations = observe(module, plan_calls(module.read_text()))
    make = next(o for o in observations if o.label.startswith("make_"))
    assert make.mode == "repr_match"
    assert "assert repr(make(3)) == '<Token>'" in render_tests("obj", observations)


def test_none_and_booleans_are_asserted_with_is(tmp_path: Path) -> None:
    module = write(tmp_path, "nothing", "def nop(n):\n    return None\n")
    rendered = render_tests("nothing", observe(module, plan_calls(module.read_text())))
    assert "assert nop(3) is None" in rendered


def test_a_generated_suite_is_valid_python_and_countable(
    tmp_path: Path, legacy_source: str
) -> None:
    import ast

    module = write(tmp_path, "legacy", legacy_source)
    rendered = render_tests("legacy", observe(module, plan_calls(legacy_source)))
    ast.parse(rendered)
    assert count_tests(rendered) == 10


def test_a_module_with_no_public_symbols_still_yields_a_valid_suite() -> None:
    rendered = render_tests("empty", [])
    assert "def test_module_imports" in rendered
    assert count_tests(rendered) == 1


def test_observing_nothing_returns_nothing(tmp_path: Path) -> None:
    module = write(tmp_path, "blank", "X = 1\n")
    assert observe(module, []) == []


def test_a_module_that_fails_to_import_yields_no_observations(tmp_path: Path) -> None:
    module = write(tmp_path, "broken", "raise RuntimeError('boom')\n\ndef f(x):\n    return x\n")
    assert observe(module, plan_calls("def f(x):\n    return x\n")) == []


def test_counting_tests_in_unparseable_source_is_zero() -> None:
    assert count_tests("def test_(:\n") == 0
