"""Writing a verified result to disk, on a branch of its own.

Kept apart from the gates deliberately: `pipeline` decides, `apply` writes. One
branch per file is what makes an unattended run reviewable, because each
change can be read, merged or dropped on its own.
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
    is_clean,
)
from relic.logging_setup import get_logger
from relic.models import MutationReport

logger = get_logger(__name__)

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
    def test_path(self) -> Path:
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
        path.write_text(application.new_source, encoding="utf-8")
        if options.write_tests:
            application.test_path.write_text(application.test_source, encoding="utf-8")
        return ""

    if not is_clean(repo):
        return ApplyFailure("the repository has uncommitted changes; commit or stash them first")

    branch = branch_name(config.run.branch_prefix, path.stem)
    try:
        previous = create_branch(repo, branch)
        path.write_text(application.new_source, encoding="utf-8")
        written = [path]
        if options.write_tests:
            application.test_path.write_text(application.test_source, encoding="utf-8")
            written.append(application.test_path)
        if options.commit:
            commit_paths(repo, written, application.commit_message())
            checkout(repo, previous)
    except (GitError, OSError) as error:
        logger.error("could not apply the refactor", extra={"path": str(path)})
        return ApplyFailure(f"could not write the result: {error}")
    return branch
