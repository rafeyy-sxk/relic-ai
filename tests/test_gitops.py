"""Git helpers, exercised against real repositories rather than mocks."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from relic.gitops import (
    GitError,
    branch_name,
    checkout,
    commit_paths,
    create_branch,
    current_branch,
    delete_branch,
    is_clean,
    is_repo,
    repo_root,
    run_git,
)


def test_a_repository_is_recognised(git_repo: Path, tmp_path: Path) -> None:
    assert is_repo(git_repo) is True
    plain = tmp_path / "plain"
    plain.mkdir()
    assert is_repo(plain) is False


def test_repo_root_resolves_from_a_subdirectory(git_repo: Path) -> None:
    nested = git_repo / "pkg" / "deep"
    nested.mkdir(parents=True)
    assert repo_root(nested).resolve() == git_repo.resolve()


def test_the_current_branch_is_reported(git_repo: Path) -> None:
    assert current_branch(git_repo) == "main"


def test_a_detached_head_reports_a_sha(git_repo: Path) -> None:
    sha = run_git(git_repo, "rev-parse", "--short", "HEAD").stdout
    run_git(git_repo, "checkout", "--detach", "HEAD")
    assert current_branch(git_repo) == sha


def test_cleanliness_tracks_modifications_not_new_files(git_repo: Path) -> None:
    assert is_clean(git_repo) is True
    (git_repo / "untracked.py").write_text("x = 1\n", encoding="utf-8")
    assert is_clean(git_repo) is True, "untracked files do not block a run"
    (git_repo / "README.md").write_text("# edited\n", encoding="utf-8")
    assert is_clean(git_repo) is False


def test_branch_names_are_unique_per_file_and_second() -> None:
    moment = datetime(2026, 9, 14, 8, 30, 0, tzinfo=UTC)
    assert branch_name("relic", "billing", moment) == "relic/billing-20260914-083000"
    assert branch_name("relic", "odd name!", moment) == "relic/odd-name--20260914-083000"


def test_creating_a_branch_returns_the_one_left_behind(git_repo: Path) -> None:
    previous = create_branch(git_repo, "relic/work")
    assert previous == "main"
    assert current_branch(git_repo) == "relic/work"
    checkout(git_repo, previous)
    assert current_branch(git_repo) == "main"


def test_committing_returns_the_new_sha(git_repo: Path) -> None:
    path = git_repo / "README.md"
    path.write_text("# changed\n", encoding="utf-8")
    sha = commit_paths(git_repo, [path], "chore: change it")
    assert len(sha) == 40
    assert run_git(git_repo, "log", "-1", "--format=%s").stdout == "chore: change it"


def test_deleting_a_branch_returns_to_the_named_one(git_repo: Path) -> None:
    create_branch(git_repo, "relic/scratch")
    delete_branch(git_repo, "relic/scratch", return_to="main")
    assert current_branch(git_repo) == "main"
    assert "relic/scratch" not in run_git(git_repo, "branch", "--list").stdout


def test_deleting_a_branch_that_is_gone_does_not_raise(git_repo: Path) -> None:
    delete_branch(git_repo, "relic/never-existed", return_to="main")
    assert current_branch(git_repo) == "main"


def test_a_failing_command_raises_with_the_reason(git_repo: Path) -> None:
    with pytest.raises(GitError, match="git checkout"):
        checkout(git_repo, "no-such-branch")


def test_an_unchecked_failure_is_returned_rather_than_raised(git_repo: Path) -> None:
    result = run_git(git_repo, "checkout", "no-such-branch", check=False)
    assert result.ok is False
    assert result.returncode != 0
