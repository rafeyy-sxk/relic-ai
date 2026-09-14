"""Git, through the command line.

An unattended agent writing to a repository needs the branch it created and the
branch it started on to be unambiguous, so this shells out to git rather than
holding repository state in memory. Every call is explicit about its working
directory, and nothing here pushes.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from relic.logging_setup import get_logger

logger = get_logger(__name__)

GIT_TIMEOUT_SECONDS = 60
_MAX_ARG_IN_ERROR = 40


class GitError(RuntimeError):
    """A git command failed."""


@dataclass(frozen=True)
class GitResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


def run_git(repo: Path, *args: str, check: bool = True) -> GitResult:
    """Run one git command in `repo`."""
    completed = subprocess.run(
        ["git", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=GIT_TIMEOUT_SECONDS,
        check=False,
    )
    result = GitResult(
        returncode=completed.returncode,
        stdout=completed.stdout.strip(),
        stderr=completed.stderr.strip(),
    )
    if check and not result.ok:
        raise GitError(f"git {_describe(args)} failed: {result.stderr or result.stdout}")
    return result


def _describe(args: tuple[str, ...]) -> str:
    """The command, short enough to read. A commit message is not an argument
    anyone needs to see repeated back to them inside an error."""
    return " ".join(arg if len(arg) <= _MAX_ARG_IN_ERROR else f"{arg[:37]}..." for arg in args)


def is_repo(path: Path) -> bool:
    """True when `path` is inside a git work tree."""
    try:
        result = run_git(path, "rev-parse", "--is-inside-work-tree", check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.ok and result.stdout == "true"


def repo_root(path: Path) -> Path:
    """The top level of the work tree containing `path`."""
    return Path(run_git(path, "rev-parse", "--show-toplevel").stdout)


def current_branch(repo: Path) -> str:
    """The checked-out branch name, or the short SHA when detached."""
    result = run_git(repo, "rev-parse", "--abbrev-ref", "HEAD")
    if result.stdout != "HEAD":
        return result.stdout
    return run_git(repo, "rev-parse", "--short", "HEAD").stdout


def is_clean(repo: Path) -> bool:
    """True when no tracked file has been modified."""
    return run_git(repo, "status", "--porcelain", "--untracked-files=no").stdout == ""


def branch_name(prefix: str, stem: str, now: datetime | None = None) -> str:
    """A branch name that is unique per file per second.

    One branch per file is what makes a run reviewable: each file's change can
    be read, merged or dropped on its own.
    """
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    safe_stem = "".join(char if char.isalnum() or char in "-_" else "-" for char in stem)
    return f"{prefix}/{safe_stem}-{stamp}"


def create_branch(repo: Path, name: str, *, base: str | None = None) -> str:
    """Create and check out `name`, returning the branch left behind."""
    previous = current_branch(repo)
    args = ["checkout", "-b", name]
    if base:
        args.append(base)
    run_git(repo, *args)
    logger.info("created branch", extra={"branch": name, "from": previous})
    return previous


def checkout(repo: Path, name: str) -> None:
    run_git(repo, "checkout", name)


def force_checkout(repo: Path, name: str) -> None:
    """Check out `name`, discarding modifications to tracked files.

    Only ever used to undo Relic's own writes. The tree is verified clean
    before a branch is created, so the only thing this can discard is what the
    failed run itself put there.
    """
    run_git(repo, "checkout", "--force", name)


def relic_branch(repo: Path, prefix: str) -> str:
    """The checked-out branch, when it is one Relic made. Otherwise empty.

    A run killed between `checkout -b` and the checkout back leaves the user on
    a `relic/...` branch. Starting a new run from there would branch every
    later file off that orphan, so both entry points ask this first.
    """
    branch = current_branch(repo)
    return branch if branch.startswith(f"{prefix}/") else ""


def commit_paths(repo: Path, paths: list[Path], message: str) -> str:
    """Stage the given paths and commit them. Returns the new commit SHA."""
    relative = [str(path.relative_to(repo)) if path.is_absolute() else str(path) for path in paths]
    run_git(repo, "add", "--", *relative)
    run_git(repo, "commit", "-m", message)
    sha = run_git(repo, "rev-parse", "HEAD").stdout
    logger.info("committed", extra={"sha": sha[:12], "files": relative})
    return sha


def delete_branch(repo: Path, name: str, *, return_to: str) -> None:
    """Check out `return_to` and delete `name`. Never raises."""
    try:
        checkout(repo, return_to)
        run_git(repo, "branch", "-D", name)
    except (GitError, OSError, subprocess.SubprocessError) as error:
        logger.warning("could not delete branch", extra={"branch": name, "error": str(error)})
