"""Generated code runs in a throwaway directory, never in the real tree."""

from __future__ import annotations

from pathlib import Path

from relic.sandbox import run_pytest, run_suite_against, sandbox

MODULE = "def double(n):\n    return n * 2\n"
PASSING = "from subject import double\n\n\ndef test_double():\n    assert double(2) == 4\n"
FAILING = "from subject import double\n\n\ndef test_double():\n    assert double(2) == 5\n"


def test_a_passing_suite_is_reported_as_passing() -> None:
    run = run_suite_against("subject", MODULE, PASSING)
    assert run.passed is True
    assert run.returncode == 0
    assert run.collected == 1
    assert run.failed == 0
    assert run.summary == "1 collected, 0 failed (passed)"


def test_a_failing_suite_is_reported_with_its_output() -> None:
    run = run_suite_against("subject", MODULE, FAILING)
    assert run.passed is False
    assert run.failed == 1
    assert "assert" in run.output


def test_a_suite_that_collects_nothing_is_not_a_pass() -> None:
    run = run_suite_against("subject", MODULE, "# no tests here\n")
    assert run.passed is False
    assert run.collected == 0
    assert run.summary == "no tests collected"


def test_a_suite_that_cannot_import_the_module_fails() -> None:
    run = run_suite_against("subject", "raise RuntimeError('boom')\n", PASSING)
    assert run.passed is False


def test_a_hanging_suite_times_out_instead_of_blocking_the_run() -> None:
    hanging = "import time\n\n\ndef test_slow():\n    time.sleep(30)\n"
    run = run_suite_against("subject", MODULE, hanging, timeout=2)
    assert run.passed is False
    assert run.returncode == -1
    assert "Timed out after 2s" in run.output


def test_mixed_results_are_counted(tmp_path: Path) -> None:
    mixed = (
        "from subject import double\n\n\n"
        "def test_ok():\n    assert double(1) == 2\n\n\n"
        "def test_bad():\n    assert double(1) == 3\n"
    )
    run = run_suite_against("subject", MODULE, mixed)
    assert run.collected == 2
    assert run.failed == 1


def test_the_sandbox_directory_is_removed_afterwards() -> None:
    with sandbox("subject", MODULE, PASSING) as box:
        root = box.root
        assert box.module_path.read_text() == MODULE
        assert box.test_path.name == "test_subject.py"
        assert run_pytest(box).passed is True
    assert not root.exists()


def test_the_sandbox_can_be_rewritten_in_place() -> None:
    with sandbox("subject", MODULE, PASSING) as box:
        assert run_pytest(box).passed is True
        box.write_module("def double(n):\n    return n * 3\n")
        assert run_pytest(box).passed is False
