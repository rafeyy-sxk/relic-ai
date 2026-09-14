"""Measurement of a file, which is what target selection rests on."""

from __future__ import annotations

import textwrap
from pathlib import Path

from relic.analysis import complexity_of, find_test_files, measure, measure_source

BRANCHY = textwrap.dedent(
    """
    def classify(n):
        if n < 0:
            return "negative"
        elif n == 0:
            return "zero"
        elif n < 10:
            return "small"
        else:
            return "large"


    class Holder:
        def keep(self, x):
            return x
    """
)


def test_branches_raise_complexity() -> None:
    assert complexity_of("def f():\n    return 1\n") == 1
    assert complexity_of(BRANCHY) > 4


def test_measure_source_counts_top_level_symbols() -> None:
    metrics = measure_source(BRANCHY)
    assert metrics.functions == 1
    assert metrics.classes == 1
    assert metrics.has_symbols is True
    assert metrics.max_block_complexity >= 4
    assert metrics.parseable is True


def test_unparseable_source_measures_as_unparseable_rather_than_raising() -> None:
    metrics = measure_source("def broken(:\n")
    assert metrics.parseable is False
    assert metrics.complexity == 0
    assert metrics.has_symbols is False
    assert complexity_of("def broken(:\n") == 0


def test_an_empty_module_has_no_symbols() -> None:
    assert measure_source("X = 1\n").has_symbols is False


def test_measuring_a_missing_file_reports_unparseable(tmp_path: Path) -> None:
    assert measure(tmp_path / "absent.py").parseable is False


def test_measuring_undecodable_bytes_reports_unparseable(tmp_path: Path) -> None:
    path = tmp_path / "binary.py"
    path.write_bytes(b"\xff\xfe\x00\x01")
    assert measure(path).parseable is False


def test_a_sibling_suite_is_found(tmp_path: Path) -> None:
    module = tmp_path / "billing.py"
    module.write_text("def f():\n    pass\n", encoding="utf-8")
    assert find_test_files(module, tmp_path) == []

    sibling = tmp_path / "test_billing.py"
    sibling.write_text("def test_f():\n    pass\n", encoding="utf-8")
    assert find_test_files(module, tmp_path) == [sibling]


def test_a_nested_tests_directory_is_searched(tmp_path: Path) -> None:
    module = tmp_path / "src" / "billing.py"
    module.parent.mkdir()
    module.write_text("def f():\n    pass\n", encoding="utf-8")
    nested = tmp_path / "tests" / "unit"
    nested.mkdir(parents=True)
    (nested / "test_billing.py").write_text("def test_f():\n    pass\n", encoding="utf-8")
    assert len(find_test_files(module, tmp_path)) == 1


def test_the_suffix_naming_convention_is_recognised(tmp_path: Path) -> None:
    module = tmp_path / "billing.py"
    module.write_text("def f():\n    pass\n", encoding="utf-8")
    (tmp_path / "billing_test.py").write_text("def test_f():\n    pass\n", encoding="utf-8")
    assert len(find_test_files(module, tmp_path)) == 1
