"""Running generated tests somewhere they cannot do damage.

Generated code is untrusted input. The previous design wrote the test file into
the source tree and overwrote the module in place before it knew whether either
was any good, so a bad generation left the repository dirty. Here every
execution happens in a temporary directory holding a copy of the module and the
generated suite, and the real tree is only touched once every gate has passed.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from relic.models import TestRun

DEFAULT_TIMEOUT_SECONDS = 120
MAX_CAPTURED_OUTPUT = 4000

_COUNT_PATTERN = re.compile(r"(\d+) (passed|failed|error|errors|skipped)")


@dataclass(frozen=True)
class Sandbox:
    """A temporary directory holding one module and one test suite."""

    root: Path
    module_path: Path
    test_path: Path

    def write_module(self, source: str) -> None:
        self.module_path.write_text(source, encoding="utf-8")

    def write_tests(self, source: str) -> None:
        self.test_path.write_text(source, encoding="utf-8")


@contextmanager
def sandbox(module_name: str, module_source: str, test_source: str = "") -> Iterator[Sandbox]:
    """Create a throwaway directory containing the module and its tests."""
    directory = Path(tempfile.mkdtemp(prefix="relic-sandbox-"))
    try:
        box = Sandbox(
            root=directory,
            module_path=directory / f"{module_name}.py",
            test_path=directory / f"test_{module_name}.py",
        )
        box.write_module(module_source)
        box.write_tests(test_source)
        yield box
    finally:
        shutil.rmtree(directory, ignore_errors=True)


def run_pytest(box: Sandbox, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> TestRun:
    """Run the sandbox's suite and report what happened.

    A timeout counts as a failure, not an error: a suite that hangs has failed
    to demonstrate anything, and an unattended run must not block on it.
    """
    started = time.monotonic()
    # -B, and clearing any cache directory, matter more here than they look.
    # A sandbox is rewritten and re-run within the same second during mutation
    # testing, and CPython trusts a .pyc whose recorded mtime matches the
    # source. Without this a mutated module can be shadowed by the bytecode of
    # the original and every mutant reads as survived.
    shutil.rmtree(box.root / "__pycache__", ignore_errors=True)
    command = [
        sys.executable,
        "-B",
        "-m",
        "pytest",
        box.test_path.name,
        "-q",
        "--tb=short",
        "-p",
        "no:cacheprovider",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=box.root,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
    except subprocess.TimeoutExpired:
        return TestRun(
            passed=False,
            returncode=-1,
            collected=0,
            failed=0,
            duration_s=time.monotonic() - started,
            output=f"Timed out after {timeout}s.",
        )

    duration = time.monotonic() - started
    output = f"{completed.stdout}\n{completed.stderr}".strip()
    collected, failed = _counts(output)
    return TestRun(
        passed=completed.returncode == 0 and collected > 0,
        returncode=completed.returncode,
        collected=collected,
        failed=failed,
        duration_s=duration,
        output=output[-MAX_CAPTURED_OUTPUT:],
    )


def _counts(output: str) -> tuple[int, int]:
    """Read the collected and failed counts out of pytest's summary line."""
    collected = failed = 0
    for number, kind in _COUNT_PATTERN.findall(output):
        count = int(number)
        if kind in ("failed", "error", "errors"):
            failed += count
            collected += count
        else:
            collected += count
    return collected, failed


def run_suite_against(
    module_name: str, module_source: str, test_source: str, timeout: int = DEFAULT_TIMEOUT_SECONDS
) -> TestRun:
    """Run one suite against one version of a module, in a fresh sandbox."""
    with sandbox(module_name, module_source, test_source) as box:
        return run_pytest(box, timeout=timeout)
