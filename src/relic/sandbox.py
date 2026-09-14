"""Running generated tests away from your repository and your credentials.

Generated code is untrusted input. The previous design wrote the test file into
the source tree and overwrote the module in place before it knew whether either
was any good, so a bad generation left the repository dirty. Here every
execution happens in a throwaway directory holding a copy of the module and the
generated suite, and the real tree is only touched once every gate has passed.

**What this is.** A directory created by `tempfile.mkdtemp()`, so outside your
repository and outside your project. The child process gets a minimal
environment built from an allowlist: no `GROQ_API_KEY`, no `ANTHROPIC_API_KEY`,
no `OPENAI_API_KEY`, no `AWS_*`, nothing else you have exported. `HOME` and
`TMPDIR` point at the throwaway directory, so code that writes to "the home
directory" writes there and it is deleted afterwards. The child is started in
its own process group and the whole group is killed on timeout and again on
teardown, so a suite that hangs or leaves a background process behind does not
outlive the run. A process that deliberately takes itself out of the group with
`setsid` survives that, and the timeout does not wait for it.

**What this is not.** It is not a security boundary. The suite runs as you, on
your machine, with your uid. It can still open the network, and it can still
read and write any path its own code names — your source tree included, if it
writes to an absolute path. Containment here is by process environment, not by
the kernel. Do not point Relic at a repository whose code, or whose model, you
would not run.
"""

from __future__ import annotations

import contextlib
import importlib.util
import os
import re
import shutil
import signal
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
# How long to wait for a killed child to be reaped. It has had SIGKILL, so
# this is generous rather than load-bearing.
REAP_TIMEOUT_SECONDS = 5.0

# Everything the child is allowed to inherit. Anything not named here — every
# provider key included — is simply absent from the subprocess environment.
# PATH and the locale variables are what an interpreter and pytest need; the
# Windows four are what CPython itself needs there.
ENV_ALLOWLIST = (
    "PATH",
    "LANG",
    "LC_ALL",
    "LC_CTYPE",
    "SYSTEMROOT",
    "COMSPEC",
    "PATHEXT",
    "NUMBER_OF_PROCESSORS",
)

_COUNT_PATTERN = re.compile(r"(\d+) (passed|failed|error|errors|skipped)")

# pytest exits 4 on a usage error, which is what a missing plugin or a bad
# argument looks like. -2 is ours, for "the sandbox could not run at all".
_SANDBOX_UNUSABLE = -2


@dataclass(frozen=True)
class Sandbox:
    """A throwaway directory holding one module and one test suite."""

    root: Path
    module_path: Path
    test_path: Path

    def write_module(self, source: str) -> None:
        self.module_path.write_text(source, encoding="utf-8")

    def write_tests(self, source: str) -> None:
        self.test_path.write_text(source, encoding="utf-8")


def requirements_missing() -> str:
    """Why the sandbox cannot run, or an empty string when it can.

    The pipeline runs every generated suite with `python -m pytest`, so an
    interpreter without pytest cannot execute a single gate. Saying that once,
    plainly, beats reporting every file as a suite that failed on the original.
    """
    if importlib.util.find_spec("pytest") is None:
        return (
            f"pytest is not importable by {sys.executable}, and Relic runs every "
            f"generated suite with it. Install it with: "
            f"{sys.executable} -m pip install pytest"
        )
    return ""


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


def child_environment(box: Sandbox) -> dict[str, str]:
    """The environment the generated suite runs under.

    Built from `ENV_ALLOWLIST` rather than from `os.environ`, so a variable is
    visible only if it was named here. `relic` loads `.env` into its own
    process environment before any of this runs, which is exactly why the
    child's environment is constructed instead of inherited.
    """
    env = {name: os.environ[name] for name in ENV_ALLOWLIST if name in os.environ}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    # Point the two directories code reaches for by habit at the throwaway one,
    # so a suite that writes to its home or to a temp file writes inside what
    # teardown deletes.
    env["HOME"] = str(box.root)
    env["USERPROFILE"] = str(box.root)
    env["TMPDIR"] = str(box.root)
    env["TEMP"] = str(box.root)
    env["TMP"] = str(box.root)
    return env


def _kill_group(process: subprocess.Popen[str]) -> None:
    """Kill the child and anything it started. Never raises.

    `start_new_session=True` makes the child a session leader, so its pid *is*
    its process-group id. Asking `os.getpgid` for it would be the obvious way
    to get that, and it is wrong here: by teardown the child has usually been
    reaped, `getpgid` raises, and every process it left behind survives.
    """
    # `communicate` has usually reaped the child by the time this runs on the
    # success path, which leaves a narrow window where the pid could in
    # principle be reused. Hitting anything would need the new owner of that
    # exact pid to have made itself a group leader inside it. Accepted: the
    # alternative is leaving escaped processes running.
    try:
        if hasattr(os, "killpg"):
            os.killpg(process.pid, signal.SIGKILL)
        else:  # pragma: no cover - Windows has no process groups to kill
            process.kill()
    except (ProcessLookupError, PermissionError, OSError):
        pass


def _give_up(process: subprocess.Popen[str], timeout: int, started: float) -> TestRun:
    """Abandon a suite that ran too long, without waiting for it to agree.

    The group kill reaches the child and everything still in its group. A
    grandchild that took itself out of the group with `setsid` is not in it,
    and it still holds the pipes it inherited — so reading them again here
    blocks for exactly as long as that process feels like living, which is the
    timeout not applying at all. Measured: a two-second timeout returning after
    fifteen. So the pipes are closed rather than read, and the direct child is
    reaped with a bound.
    """
    _kill_group(process)
    for pipe in (process.stdout, process.stderr):
        if pipe is not None:
            with contextlib.suppress(OSError):
                pipe.close()
    with contextlib.suppress(subprocess.TimeoutExpired):
        process.wait(timeout=REAP_TIMEOUT_SECONDS)
    return TestRun(
        passed=False,
        timed_out=True,
        returncode=-1,
        collected=0,
        failed=0,
        duration_s=time.monotonic() - started,
        output=f"Timed out after {timeout}s.",
    )


def run_pytest(box: Sandbox, timeout: int = DEFAULT_TIMEOUT_SECONDS) -> TestRun:
    """Run the sandbox's suite and report what happened.

    A timeout is reported as a timeout rather than as a failure: a suite that
    hangs has demonstrated nothing either way, and the mutation guard must not
    bank a kill it did not earn. The whole process group is killed, so a test
    that spawned a background process does not outlive the run — see `_give_up`
    for the one that can.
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
        process = subprocess.Popen(
            command,
            cwd=box.root,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=child_environment(box),
            start_new_session=True,
        )
    except OSError as error:  # pragma: no cover - the interpreter is always there
        return TestRun(
            passed=False,
            returncode=_SANDBOX_UNUSABLE,
            collected=0,
            failed=0,
            duration_s=time.monotonic() - started,
            output=f"could not start the sandbox: {error}",
        )

    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        return _give_up(process, timeout, started)
    finally:
        # Anything the suite left running belongs to the group, not to us.
        _kill_group(process)

    duration = time.monotonic() - started
    output = f"{stdout}\n{stderr}".strip()
    collected, failed = _counts(output)
    return TestRun(
        passed=process.returncode == 0 and collected > 0,
        returncode=process.returncode,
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
