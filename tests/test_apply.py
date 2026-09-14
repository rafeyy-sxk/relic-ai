"""Writing a verified result: one branch per file, and nothing on a dirty tree."""

from __future__ import annotations

from pathlib import Path

from relic.config import Config, GuardConfig, ProviderConfig
from relic.gitops import current_branch, is_clean, run_git
from relic.models import Outcome
from relic.pipeline import refactor_file
from relic.providers import build
from relic.providers.base import Provider

REFACTORABLE = (
    "def total(items):\n"
    "    result = 0\n"
    "    for item in items:\n"
    "        result = result + item\n"
    "    return result\n"
)


def mock_provider() -> Provider:
    return build("mock", ProviderConfig(name="mock"))


def config_for(repo: Path) -> Config:
    return Config(path=repo / "relic.toml", guards=GuardConfig(min_mutation_score=0.5))


def test_a_successful_run_commits_to_its_own_branch_and_returns_to_the_original(
    git_repo: Path,
) -> None:
    target = git_repo / "legacy.py"
    target.write_text(REFACTORABLE, encoding="utf-8")
    run_git(git_repo, "add", ".")
    run_git(git_repo, "commit", "-m", "add legacy")

    result = refactor_file(target, mock_provider(), config_for(git_repo), repo=git_repo)

    assert result.outcome is Outcome.REFACTORED
    assert result.branch is not None
    assert result.branch.startswith("relic/legacy-")
    assert current_branch(git_repo) == "main", "the run must leave you where it found you"
    assert is_clean(git_repo)
    assert "result = 0" in target.read_text(), "main is untouched"

    branches = run_git(git_repo, "branch", "--list").stdout
    assert result.branch in branches

    run_git(git_repo, "checkout", result.branch)
    assert "sum(items)" in target.read_text()
    assert (git_repo / "test_legacy.py").is_file()


def test_the_commit_message_carries_the_evidence(git_repo: Path) -> None:
    target = git_repo / "legacy.py"
    target.write_text(REFACTORABLE, encoding="utf-8")
    run_git(git_repo, "add", ".")
    run_git(git_repo, "commit", "-m", "add legacy")

    result = refactor_file(target, mock_provider(), config_for(git_repo), repo=git_repo)
    assert result.branch is not None
    message = run_git(git_repo, "log", "-1", "--format=%B", result.branch).stdout

    assert "behind a generated safety net" in message
    assert "Complexity" in message
    assert "planted defects" in message


def test_a_dirty_repository_is_refused_rather_than_committed_over(git_repo: Path) -> None:
    target = git_repo / "legacy.py"
    target.write_text(REFACTORABLE, encoding="utf-8")
    run_git(git_repo, "add", ".")
    run_git(git_repo, "commit", "-m", "add legacy")
    (git_repo / "legacy.py").write_text(REFACTORABLE + "\n# uncommitted\n", encoding="utf-8")

    result = refactor_file(target, mock_provider(), config_for(git_repo), repo=git_repo)

    assert result.outcome is Outcome.ERROR
    assert "uncommitted changes" in result.detail
    assert current_branch(git_repo) == "main"


def test_two_files_get_two_branches(git_repo: Path) -> None:
    for name in ("alpha", "beta"):
        (git_repo / f"{name}.py").write_text(REFACTORABLE, encoding="utf-8")
    run_git(git_repo, "add", ".")
    run_git(git_repo, "commit", "-m", "add modules")

    branches = []
    for name in ("alpha", "beta"):
        result = refactor_file(
            git_repo / f"{name}.py", mock_provider(), config_for(git_repo), repo=git_repo
        )
        assert result.outcome is Outcome.REFACTORED
        branches.append(result.branch)

    assert branches[0] != branches[1]
    assert all(b is not None for b in branches)


def commit_module(repo: Path, name: str = "legacy") -> Path:
    target = repo / f"{name}.py"
    target.write_text(REFACTORABLE, encoding="utf-8")
    run_git(repo, "add", ".")
    run_git(repo, "commit", "-m", f"add {name}")
    return target


def reject_every_commit(repo: Path) -> None:
    """The ordinary case: a lint hook that says no. Black, lint-staged, husky."""
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text('#!/bin/sh\necho "lint: nope" >&2\nexit 1\n', encoding="utf-8")
    hook.chmod(0o755)


def test_a_failed_commit_leaves_the_checkout_exactly_where_it_found_it(git_repo: Path) -> None:
    """The untested branch that strands a user on a relic branch with a dirty tree.

    Everything after `checkout -b` used to run without a try/finally, so a
    pre-commit hook that rejected the write left the operator on Relic's branch
    with staged changes, and `relic` exited zero.
    """
    target = commit_module(git_repo)
    reject_every_commit(git_repo)

    result = refactor_file(target, mock_provider(), config_for(git_repo), repo=git_repo)

    assert result.outcome is Outcome.ERROR
    assert "could not write the result" in result.detail
    assert "lint: nope" in result.detail
    assert current_branch(git_repo) == "main"
    assert is_clean(git_repo)
    assert run_git(git_repo, "status", "--porcelain").stdout == ""
    assert run_git(git_repo, "branch", "--list", "relic/*").stdout == ""
    assert target.read_text() == REFACTORABLE
    assert not (git_repo / "test_legacy.py").exists()


def test_a_failed_commit_does_not_dump_the_commit_message_into_the_error(
    git_repo: Path,
) -> None:
    target = commit_module(git_repo)
    reject_every_commit(git_repo)

    result = refactor_file(target, mock_provider(), config_for(git_repo), repo=git_repo)

    assert "behind a generated safety net" not in result.detail
    assert len(result.detail.splitlines()) == 1


def test_an_existing_test_file_is_never_overwritten(git_repo: Path) -> None:
    """`foo.py` beside `test_foo.py` is pytest's own documented layout."""
    target = commit_module(git_repo, "pricing")
    handwritten = git_repo / "test_pricing.py"
    handwritten.write_text("def test_the_2019_rounding_bug():\n    assert True\n", encoding="utf-8")
    run_git(git_repo, "add", ".")
    run_git(git_repo, "commit", "-m", "add hand-written tests")

    result = refactor_file(target, mock_provider(), config_for(git_repo), repo=git_repo)

    assert result.outcome is Outcome.REFACTORED
    assert result.branch is not None
    run_git(git_repo, "checkout", result.branch)
    assert "2019_rounding_bug" in handwritten.read_text()
    assert (git_repo / "test_pricing_relic.py").is_file()


def test_an_untracked_test_file_is_never_overwritten(git_repo: Path) -> None:
    """`git status --untracked-files=no` means the dirty check cannot see it.

    That is the version where the content is unrecoverable: it exists in no
    commit, so overwriting it destroys it permanently.
    """
    target = commit_module(git_repo, "billing")
    untracked = git_repo / "test_billing.py"
    untracked.write_text("# written this morning, never committed\n", encoding="utf-8")

    result = refactor_file(target, mock_provider(), config_for(git_repo), repo=git_repo)

    assert result.outcome is Outcome.REFACTORED
    assert untracked.read_text() == "# written this morning, never committed\n"


def test_the_file_is_refused_when_both_test_paths_are_taken(git_repo: Path) -> None:
    target = commit_module(git_repo, "orders")
    for name in ("test_orders.py", "test_orders_relic.py"):
        (git_repo / name).write_text("# mine\n", encoding="utf-8")
    run_git(git_repo, "add", ".")
    run_git(git_repo, "commit", "-m", "add tests")

    result = refactor_file(target, mock_provider(), config_for(git_repo), repo=git_repo)

    assert result.outcome is Outcome.ERROR
    assert "refusing to overwrite an existing test file" in result.detail
    assert current_branch(git_repo) == "main"
    assert run_git(git_repo, "branch", "--list", "relic/*").stdout == ""
    assert (git_repo / "test_orders.py").read_text() == "# mine\n"


def test_a_write_failure_outside_a_repository_puts_the_original_back(tmp_path: Path) -> None:
    """`relic refactor` on a loose file has no branch to fall back to."""
    loose = tmp_path / "loose.py"
    loose.write_text(REFACTORABLE, encoding="utf-8")
    tmp_path.chmod(0o555)  # existing files stay writable; new ones cannot be created
    try:
        result = refactor_file(loose, mock_provider(), config_for(tmp_path), repo=None)
    finally:
        tmp_path.chmod(0o755)

    assert result.outcome is Outcome.ERROR
    assert "could not write the result" in result.detail
    assert loose.read_text() == REFACTORABLE


def test_a_repository_with_no_commits_gets_a_verdict_not_an_exception(
    tmp_path: Path,
) -> None:
    """`git rev-parse --abbrev-ref HEAD` fails there, and `is_clean` says clean.

    Reading the current branch is a git call like any other. Outside the
    try/except it was an exception escaping a function whose callers are
    promised a verdict, which takes the whole unattended run with it.
    """
    repo = tmp_path / "fresh"
    repo.mkdir()
    run_git(repo, "init", "-q", "-b", "main")
    run_git(repo, "config", "user.email", "test@example.com")
    run_git(repo, "config", "user.name", "Test")
    target = repo / "legacy.py"
    target.write_text(REFACTORABLE, encoding="utf-8")

    result = refactor_file(target, mock_provider(), config_for(repo), repo=repo)

    assert result.outcome is Outcome.ERROR
    assert "could not read the current branch" in result.detail
