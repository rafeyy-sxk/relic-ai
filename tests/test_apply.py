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
