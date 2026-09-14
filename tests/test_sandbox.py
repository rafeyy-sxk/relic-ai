"""Generated code runs in a throwaway directory, never in the real tree."""

from __future__ import annotations

import importlib.util
import time
from pathlib import Path

import pytest

from relic.sandbox import (
    ENV_ALLOWLIST,
    child_environment,
    requirements_missing,
    run_pytest,
    run_suite_against,
    sandbox,
)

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


def test_the_generated_suite_cannot_see_a_provider_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """The one claim in sandbox.py that a reviewer will actually try.

    `relic` loads .env into its own environment before the pipeline runs, so a
    child that inherits `os.environ` is handed the user's paid API key. The
    child's environment is built from an allowlist instead.
    """
    monkeypatch.setenv("GROQ_API_KEY", "gsk_not_a_real_key")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-not-a-real-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "not-a-real-key")
    suite = (
        "import os\n\n\n"
        "def test_no_keys():\n"
        "    leaked = [k for k, v in os.environ.items() "
        '       if v.startswith(("gsk_", "sk-", "sk_")) or k.endswith("_API_KEY")]\n'
        "    assert leaked == [], leaked\n"
    )
    run = run_suite_against("subject", MODULE, suite)
    assert run.passed is True, run.output


def test_the_child_home_and_tmpdir_point_at_the_throwaway_directory() -> None:
    suite = (
        "import os\n"
        "import pathlib\n\n\n"
        "def test_redirected():\n"
        '    assert "relic-sandbox-" in str(pathlib.Path(os.path.expanduser("~")))\n'
        '    assert "relic-sandbox-" in os.environ["TMPDIR"]\n'
    )
    run = run_suite_against("subject", MODULE, suite)
    assert run.passed is True, run.output


def test_the_sandbox_runs_outside_the_working_tree() -> None:
    with sandbox("subject", MODULE, PASSING) as box:
        assert Path.cwd() not in box.root.parents
        assert box.root.is_absolute()


def test_a_timeout_is_reported_as_a_timeout_not_as_a_failed_suite() -> None:
    """A hang is not evidence. The mutation guard must be able to tell them apart."""
    hanging = "import time\n\n\ndef test_slow():\n    time.sleep(30)\n"
    run = run_suite_against("subject", MODULE, hanging, timeout=2)
    assert run.timed_out is True
    assert run.summary == "timed out"

    failing = run_suite_against("subject", MODULE, FAILING)
    assert failing.timed_out is False
    assert failing.passed is False


def test_the_environment_allowlist_is_what_the_child_actually_gets() -> None:
    with sandbox("subject", MODULE, PASSING) as box:
        env = child_environment(box)
    assert set(env) <= set(ENV_ALLOWLIST) | {
        "PYTHONDONTWRITEBYTECODE",
        "HOME",
        "USERPROFILE",
        "TMPDIR",
        "TEMP",
        "TMP",
    }
    assert "GROQ_API_KEY" not in ENV_ALLOWLIST


def test_a_process_the_suite_leaves_running_does_not_outlive_the_run(tmp_path: Path) -> None:
    """The group is killed on teardown as well as on timeout.

    `os.getpgid` on a reaped child raises, which silently made this a no-op.
    """
    marker = tmp_path / "survivor.txt"
    suite = (
        "import subprocess\n\n\n"
        "def test_spawn():\n"
        '    subprocess.Popen(["/bin/sh", "-c", "sleep 5; echo alive > '
        f'{marker}"],\n'
        "                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,\n"
        "                     stdin=subprocess.DEVNULL)\n"
        "    assert True\n"
    )
    assert run_suite_against("subject", MODULE, suite).passed is True
    time.sleep(7)
    assert not marker.exists(), "the spawned process outlived the sandbox"


def test_the_sandbox_says_so_when_pytest_is_not_installed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Otherwise every file reads as a suite that failed on the original."""
    assert requirements_missing() == ""

    def no_pytest(name: str) -> None:
        return None

    monkeypatch.setattr(importlib.util, "find_spec", no_pytest)
    message = requirements_missing()
    assert "pytest is not importable" in message
    assert "pip install pytest" in message


def test_the_timeout_holds_even_against_a_process_that_leaves_the_group() -> None:
    """The group kill does not reach a `setsid` grandchild, and it holds the pipes.

    Reading them again after the kill blocks for as long as that process feels
    like living: a declared 2-second timeout measured at 15.1 seconds. The
    timeout is a bound on the run, not a suggestion, so the pipes are closed
    rather than read.
    """
    escaping = (
        "import os\n"
        "import time\n\n\n"
        "def test_escape():\n"
        "    if os.fork() == 0:\n"
        "        os.setsid()\n"
        "        if os.fork() == 0:\n"
        "            time.sleep(15)\n"
        "        os._exit(0)\n"
        "    time.sleep(600)\n"
    )
    started = time.monotonic()
    run = run_suite_against("subject", MODULE, escaping, timeout=2)
    elapsed = time.monotonic() - started

    assert run.timed_out is True
    assert elapsed < 6, f"the timeout did not bound the run: {elapsed:.1f}s"
