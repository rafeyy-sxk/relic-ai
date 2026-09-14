"""Choosing arguments: names decide the shape, the module decides the values."""

from __future__ import annotations

from relic.sampling import ArgumentSampler, boundaries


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
