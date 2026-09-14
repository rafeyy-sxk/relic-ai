"""Target selection: which files the agent picks for itself, and why."""

from __future__ import annotations

import textwrap
from pathlib import Path

from relic.config import ScannerConfig
from relic.scanner import scan, score_candidate

SIMPLE = "def add(a, b):\n    return a + b\n"
TANGLED = textwrap.dedent(
    """
    def route(order, kind, priority, express):
        if kind == "a":
            if priority > 5:
                return "a-high"
            elif express:
                return "a-express"
            else:
                return "a-low"
        elif kind == "b":
            if priority > 5:
                return "b-high"
            return "b-low"
        elif kind == "c":
            return "c"
        for item in order:
            if item:
                return item
        return None
    """
)


def write(root: Path, relative: str, source: str) -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def test_the_most_tangled_file_ranks_first(tmp_path: Path) -> None:
    write(tmp_path, "simple.py", SIMPLE * 8)
    tangled = write(tmp_path, "tangled.py", TANGLED)

    ranked = scan(tmp_path, ScannerConfig(min_complexity=1))

    assert ranked[0].path == tangled
    assert ranked[0].score > ranked[-1].score


def test_an_untested_file_outranks_an_equally_complex_tested_one(tmp_path: Path) -> None:
    write(tmp_path, "tested.py", TANGLED)
    write(tmp_path, "test_tested.py", "def test_route():\n    pass\n")
    untested = write(tmp_path, "untested.py", TANGLED)

    ranked = scan(tmp_path, ScannerConfig(min_complexity=1))

    assert ranked[0].path == untested
    assert ranked[0].has_tests is False
    assert "no tests found" in ranked[0].reasons


def test_test_files_are_never_candidates(tmp_path: Path) -> None:
    write(tmp_path, "test_thing.py", TANGLED)
    write(tmp_path, "thing_test.py", TANGLED)
    assert scan(tmp_path, ScannerConfig(min_complexity=1)) == []


def test_excluded_directories_are_not_walked(tmp_path: Path) -> None:
    write(tmp_path, ".venv/lib/vendored.py", TANGLED)
    write(tmp_path, "node_modules/pkg/thing.py", TANGLED)
    kept = write(tmp_path, "app/service.py", TANGLED)
    assert [c.path for c in scan(tmp_path, ScannerConfig(min_complexity=1))] == [kept]


def test_boilerplate_filenames_are_skipped(tmp_path: Path) -> None:
    write(tmp_path, "setup.py", TANGLED)
    write(tmp_path, "conftest.py", TANGLED)
    write(tmp_path, "pkg/__init__.py", TANGLED)
    assert scan(tmp_path, ScannerConfig(min_complexity=1)) == []


def test_a_file_below_the_complexity_floor_is_not_worth_a_run(tmp_path: Path) -> None:
    path = write(tmp_path, "simple.py", SIMPLE)
    candidate, reason = score_candidate(path, tmp_path, ScannerConfig(min_complexity=5))
    assert candidate is None
    assert "below min_complexity" in reason


def test_a_file_too_long_to_prompt_reliably_is_rejected_with_its_size(tmp_path: Path) -> None:
    path = write(tmp_path, "huge.py", TANGLED * 40)
    candidate, reason = score_candidate(path, tmp_path, ScannerConfig(max_file_lines=50))
    assert candidate is None
    assert "exceeds max_file_lines=50" in reason


def test_a_file_with_nothing_to_refactor_is_rejected(tmp_path: Path) -> None:
    path = write(tmp_path, "constants.py", "A = 1\nB = 2\n")
    candidate, reason = score_candidate(path, tmp_path, ScannerConfig(min_complexity=0))
    assert candidate is None
    assert reason == "defines no functions or classes"


def test_an_unparseable_file_is_rejected(tmp_path: Path) -> None:
    path = write(tmp_path, "broken.py", "def nope(:\n")
    candidate, reason = score_candidate(path, tmp_path, ScannerConfig(min_complexity=0))
    assert candidate is None
    assert reason == "does not parse"


def test_the_limit_caps_the_result(tmp_path: Path) -> None:
    for index in range(5):
        write(tmp_path, f"mod{index}.py", TANGLED)
    assert len(scan(tmp_path, ScannerConfig(min_complexity=1), limit=2)) == 2


def test_ranking_is_stable_across_runs(tmp_path: Path) -> None:
    for index in range(4):
        write(tmp_path, f"mod{index}.py", TANGLED)
    first = [c.path for c in scan(tmp_path, ScannerConfig(min_complexity=1))]
    second = [c.path for c in scan(tmp_path, ScannerConfig(min_complexity=1))]
    assert first == second


def test_a_candidate_carries_the_reasons_it_scored(tmp_path: Path) -> None:
    write(tmp_path, "tangled.py", TANGLED)
    candidate = scan(tmp_path, ScannerConfig(min_complexity=1))[0]
    assert any(r.startswith("complexity ") for r in candidate.reasons)
    assert any(r.endswith(" lines") for r in candidate.reasons)
    assert candidate.to_dict()["path"].endswith("tangled.py")
