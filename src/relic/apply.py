"""Writing a verified result to disk, on a branch of its own.

Kept apart from the gates deliberately: `pipeline` decides, `apply` writes. One
branch per file is what makes an unattended run reviewable, because each
change can be read, merged or dropped on its own.

Two rules govern everything here, and both exist because an unattended agent
is writing to somebody else's checkout.

1. **It never overwrites a file it did not create.** A hand-written
   `test_foo.py` beside `foo.py` is pytest's own documented layout, and an
   uncommitted one is invisible to the dirty-tree refusal. So the generated
   suite goes to a path that does not exist yet, or the file is refused.
2. **Every path out of here puts the checkout back.** Any failure after the
   branch is created — a pre-commit hook, a full disk, a permission — restores
   the original branch and removes what was written, and says so if it could
   not. Leaving somebody on a `relic/...` branch with a dirty tree and exiting
   zero is worse than not running at all.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from relic.analysis import FileMetrics
from relic.config import Config
from relic.gitops import (
    GitError,
    branch_name,
    checkout,
    commit_paths,
    create_branch,
    current_branch,
    delete_branch,
    force_checkout,
    is_clean,
)
from relic.logging_setup import get_logger
from relic.models import MutationReport

logger = get_logger(__name__)

# What the generated suite is called when `test_<stem>.py` is already taken by
# somebody's own tests.
RELIC_TEST_SUFFIX = "_relic"

COMMIT_TEMPLATE = """\
refactor: simplify {name} behind a generated safety net

{summary}

Complexity {before} -> {after}. Verified by {tests} generated characterization
tests, which killed {killed} of {total} planted defects before the refactor was
applied.
"""


@dataclass(frozen=True)
class ApplyOptions:
    """What the write step is allowed to do."""

    write_tests: bool = True
    commit: bool = True


@dataclass(frozen=True)
class Application:
    """Everything needed to write one verified result to disk."""

    path: Path
    new_source: str
    test_source: str
    summary: str
    before: FileMetrics
    after: FileMetrics
    mutation: MutationReport
    tests_generated: int

    @property
    def preferred_test_path(self) -> Path:
        """Where the suite goes when nothing is in the way."""
        return self.path.with_name(f"test_{self.path.stem}.py")

    def commit_message(self) -> str:
        return COMMIT_TEMPLATE.format(
            name=self.path.name,
            summary=self.summary or "Applied an automated refactor.",
            before=self.before.complexity,
            after=self.after.complexity,
            tests=self.tests_generated,
            killed=self.mutation.killed,
            total=self.mutation.total,
        )


@dataclass(frozen=True)
class ApplyFailure:
    detail: str


def choose_test_path(path: Path) -> Path | None:
    """A test file path for `path` that does not already exist, or None.

    Relic overwrote whatever sat at `test_<stem>.py`. For a committed file that
    is recoverable; for an uncommitted one the content is gone, and
    `git status --untracked-files=no` means the dirty-tree refusal never saw
    it. Nothing here writes over an existing file.
    """
    candidates = (
        path.with_name(f"test_{path.stem}.py"),
        path.with_name(f"test_{path.stem}{RELIC_TEST_SUFFIX}.py"),
    )
    return next((candidate for candidate in candidates if not candidate.exists()), None)


def _write(application: Application, test_path: Path | None) -> list[Path]:
    """Write the module and, if there is one, the suite. Returns what was written."""
    written = [application.path]
    application.path.write_text(application.new_source, encoding="utf-8")
    if test_path is not None:
        test_path.write_text(application.test_source, encoding="utf-8")
        written.append(test_path)
    return written


def _apply_without_git(application: Application, options: ApplyOptions) -> str | ApplyFailure:
    """Write in place, which is what `relic refactor` on a loose file does.

    There is no branch to fall back to here, so the original source is held in
    memory and put back if the second write fails.
    """
    test_path = choose_test_path(application.path) if options.write_tests else None
    if options.write_tests and test_path is None:
        return ApplyFailure(_refusal(application.path))
    original = application.path.read_text(encoding="utf-8")
    try:
        _write(application, test_path)
    except OSError as error:
        application.path.write_text(original, encoding="utf-8")
        if test_path is not None:
            test_path.unlink(missing_ok=True)
        return ApplyFailure(f"could not write the result: {error}")
    return ""


def _refusal(path: Path) -> str:
    return (
        f"refusing to overwrite an existing test file: both test_{path.stem}.py and "
        f"test_{path.stem}{RELIC_TEST_SUFFIX}.py are already there. Move or delete one "
        f"of them, or run with tests disabled."
    )


def _restore(repo: Path, previous: str, branch: str, created: list[Path], *, keep: bool) -> str:
    """Put the checkout back where the run found it. Returns what could not be.

    `git checkout --force` resets tracked files, so the only thing it leaves
    behind is a file that did not exist before this call made it. The branch is
    deleted only when it carries no commit: if the commit landed and it was the
    checkout back that failed, the branch holds real work and deleting it would
    be the destructive act this function exists to avoid.
    """
    for path in created:
        try:
            path.unlink(missing_ok=True)
        except OSError as error:  # pragma: no cover - unlink in a writable tree
            logger.warning("could not remove", extra={"path": str(path), "error": str(error)})
    try:
        force_checkout(repo, previous)
    except (GitError, OSError) as error:
        logger.error("could not return to the original branch", extra={"branch": previous})
        return (
            f" The checkout could not be returned to {previous} ({error}); "
            f"it is on {branch}. Run: git checkout --force {previous}"
        )
    if not keep:
        delete_branch(repo, branch, return_to=previous)
    return ""


def apply_result(
    application: Application,
    *,
    config: Config,
    repo: Path | None,
    options: ApplyOptions,
) -> str | ApplyFailure:
    """Write the verified result on a branch of its own, and return its name.

    Outside a git repository the file is written in place and the branch name
    is empty, which is what `relic refactor` on a loose file does.
    """
    path = application.path
    if repo is None:
        return _apply_without_git(application, options)

    if not is_clean(repo):
        return ApplyFailure("the repository has uncommitted changes; commit or stash them first")

    test_path = choose_test_path(path) if options.write_tests else None
    if options.write_tests and test_path is None:
        return ApplyFailure(_refusal(path))

    created = [p for p in (test_path,) if p is not None and not p.exists()]
    branch = branch_name(config.run.branch_prefix, path.stem)
    try:
        # Not a formality: `git rev-parse --abbrev-ref HEAD` fails in a
        # repository with no commits yet, and `is_clean` calls that one clean.
        # Outside a try this is an exception escaping a function whose callers
        # are promised a verdict, and it takes the whole unattended run with it.
        previous = current_branch(repo)
    except (GitError, OSError) as error:
        return ApplyFailure(f"could not read the current branch: {error}")
    committed = False
    try:
        create_branch(repo, branch)
        written = _write(application, test_path)
        if options.commit:
            commit_paths(repo, written, application.commit_message())
            committed = True
            checkout(repo, previous)
    except (GitError, OSError) as error:
        logger.error("could not apply the refactor", extra={"path": str(path)})
        stranded = _restore(repo, previous, branch, created, keep=committed)
        return ApplyFailure(f"could not write the result: {error}.{stranded}")
    return branch
