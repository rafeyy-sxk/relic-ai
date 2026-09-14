"""Unattended mode. The guards are the operator, so each one is tested."""

from __future__ import annotations

import textwrap
from pathlib import Path

import pytest

from relic.config import Config, GuardConfig, ProviderConfig, RunConfig, ScannerConfig
from relic.gitops import current_branch, run_git
from relic.ledger import RunLedger
from relic.models import FileResult, Outcome
from relic.providers import build
from relic.providers.base import (
    CompletionRequest,
    CompletionResult,
    Provider,
    ProviderError,
)
from relic.watcher import WatchError, WatchOptions, watch

REFACTORABLE = textwrap.dedent(
    """
    def total(items):
        result = 0
        for item in items:
            result = result + item
        return result


    def biggest(numbers):
        if not numbers:
            return None
        top = numbers[0]
        for n in numbers:
            if n > top:
                top = n
        return top
    """
).lstrip()


def make_config(root: Path, **run: object) -> Config:
    return Config(
        path=root / "relic.toml",
        run=RunConfig(**run),  # type: ignore[arg-type]
        scanner=ScannerConfig(min_complexity=1),
        guards=GuardConfig(min_mutation_score=0.5, max_mutants=6),
    )


def mock_provider() -> Provider:
    return build("mock", ProviderConfig(name="mock"))


def seed(repo: Path, *names: str) -> None:
    for name in names:
        (repo / f"{name}.py").write_text(REFACTORABLE, encoding="utf-8")
    run_git(repo, "add", ".")
    run_git(repo, "commit", "-m", "seed")


def test_a_run_works_through_the_repository_on_its_own(git_repo: Path) -> None:
    seed(git_repo, "alpha", "beta")

    ledger = watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=5))

    assert ledger.counts()["refactored"] >= 2
    assert ledger.finished_at is not None
    assert current_branch(git_repo) == "main"
    assert {r.branch for r in ledger.refactored} != {None}
    assert ledger.path.is_file()


def test_max_files_bounds_a_run(git_repo: Path) -> None:
    seed(git_repo, "alpha", "beta", "gamma", "delta")

    ledger = watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=2))

    assert len(ledger.results) == 2
    assert ledger.considered >= 4, "it saw more than it touched"


def test_max_files_falls_back_to_the_configured_limit(git_repo: Path) -> None:
    seed(git_repo, "alpha", "beta", "gamma")

    ledger = watch(git_repo, mock_provider(), make_config(git_repo, max_files=1))

    assert len(ledger.results) == 1


def test_files_are_taken_in_rank_order(git_repo: Path) -> None:
    (git_repo / "simple.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (git_repo / "tangled.py").write_text(REFACTORABLE, encoding="utf-8")
    run_git(git_repo, "add", ".")
    run_git(git_repo, "commit", "-m", "seed")

    ledger = watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=1))

    assert ledger.results[0].path.endswith("tangled.py")


def test_a_dirty_repository_is_refused_before_any_work_starts(git_repo: Path) -> None:
    seed(git_repo, "alpha")
    (git_repo / "README.md").write_text("# edited\n", encoding="utf-8")

    with pytest.raises(WatchError, match="uncommitted tracked changes"):
        watch(git_repo, mock_provider(), make_config(git_repo))


def test_a_dry_run_is_allowed_on_a_dirty_repository_and_changes_nothing(
    git_repo: Path,
) -> None:
    seed(git_repo, "alpha")
    (git_repo / "README.md").write_text("# edited\n", encoding="utf-8")
    before = (git_repo / "alpha.py").read_text()

    ledger = watch(
        git_repo, mock_provider(), make_config(git_repo), WatchOptions(dry_run=True, max_files=2)
    )

    assert ledger.dry_run is True
    assert (git_repo / "alpha.py").read_text() == before
    assert run_git(git_repo, "branch", "--list", "relic/*").stdout == ""


def test_a_resumed_run_skips_what_the_first_one_finished(git_repo: Path) -> None:
    seed(git_repo, "alpha", "beta", "gamma")

    first = watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=1))
    assert len(first.results) == 1
    done = first.results[0].path

    second = watch(
        git_repo,
        mock_provider(),
        make_config(git_repo),
        WatchOptions(max_files=2, resume=first.run_id),
    )

    assert second.run_id == first.run_id
    assert len(second.results) == 2, "one carried over plus one more, because the cap is now 2"
    assert [r.path for r in second.results].count(done) == 1
    assert RunLedger.load(second.path).run_id == first.run_id


def test_resuming_a_run_that_does_not_exist_says_so(git_repo: Path) -> None:
    seed(git_repo, "alpha")
    with pytest.raises(WatchError, match="No ledger for run"):
        watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(resume="nope"))


def test_a_missing_directory_is_reported(tmp_path: Path) -> None:
    with pytest.raises(WatchError, match="is not a directory"):
        watch(tmp_path / "absent", mock_provider(), make_config(tmp_path))


def test_a_run_outside_a_repository_still_works(tmp_path: Path) -> None:
    (tmp_path / "alpha.py").write_text(REFACTORABLE, encoding="utf-8")

    ledger = watch(tmp_path, mock_provider(), make_config(tmp_path), WatchOptions(max_files=1))

    assert ledger.results[0].outcome is Outcome.REFACTORED
    assert ledger.results[0].branch is None
    assert "sum(items)" in (tmp_path / "alpha.py").read_text()


def test_progress_is_reported_as_each_file_finishes(git_repo: Path) -> None:
    seed(git_repo, "alpha", "beta")
    seen: list[FileResult] = []

    watch(
        git_repo,
        mock_provider(),
        make_config(git_repo),
        WatchOptions(max_files=2),
        on_result=seen.append,
    )

    assert len(seen) == 2
    assert all(isinstance(r, FileResult) for r in seen)


def test_a_file_that_fails_a_gate_is_left_exactly_as_it_was(git_repo: Path) -> None:
    """mock-naive changes behaviour, so gate three must refuse it."""
    source = "def total(items):\n    result = 100\n    for item in items:\n        result += item\n    return result\n"  # noqa: E501
    (git_repo / "alpha.py").write_text(source, encoding="utf-8")
    run_git(git_repo, "add", ".")
    run_git(git_repo, "commit", "-m", "seed")
    naive = build("mock-naive", ProviderConfig(name="mock-naive"))

    ledger = watch(git_repo, naive, make_config(git_repo), WatchOptions(max_files=1))

    assert ledger.results[0].outcome is Outcome.SKIPPED_VERIFICATION
    assert (git_repo / "alpha.py").read_text() == source
    assert run_git(git_repo, "branch", "--list", "relic/*").stdout == ""


def test_the_ledger_records_the_provider_and_model_that_ran(git_repo: Path) -> None:
    seed(git_repo, "alpha")

    ledger = watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=1))

    assert ledger.provider == "mock"
    assert ledger.model == "deterministic-rewrites"
    assert ledger.results[0].provider == "mock"


class BrokenProvider:
    """A provider whose calls fail, so every file ends in Outcome.ERROR."""

    name = "broken"
    model = "always-fails"

    def available(self) -> bool:
        return True

    def complete(self, request: CompletionRequest) -> CompletionResult:
        raise ProviderError("the provider is down")


def test_a_run_stops_when_an_error_leaves_the_tree_dirty(
    git_repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The second untested branch in the write path.

    Continuing after an error that left work behind would pile the next file's
    branch on top of it. The pre-flight check has to pass and the post-error
    check has to fail, which is what the counter below arranges.
    """
    seed(git_repo, "alpha", "beta", "gamma")
    calls = {"n": 0}

    def sometimes_clean(repo: Path) -> bool:
        calls["n"] += 1
        return calls["n"] == 1

    monkeypatch.setattr("relic.watcher.is_clean", sometimes_clean)

    ledger = watch(git_repo, BrokenProvider(), make_config(git_repo), WatchOptions(max_files=3))

    assert len(ledger.results) == 1, "it must stop, not work through the rest"
    assert ledger.results[0].outcome is Outcome.ERROR


def test_a_run_refuses_to_start_on_a_branch_relic_left_behind(git_repo: Path) -> None:
    """A run killed mid-apply strands the checkout on a relic branch.

    Starting there would branch every later file off that orphan, so each
    branch would carry a foreign file's diff.
    """
    seed(git_repo, "alpha")
    run_git(git_repo, "checkout", "-b", "relic/alpha-20260101-000000")

    with pytest.raises(WatchError, match="which Relic created"):
        watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=1))


def test_max_files_caps_the_run_not_each_invocation_of_it(git_repo: Path) -> None:
    """Three resumes of a `--max-files 2` run used to act on six files."""
    seed(git_repo, "alpha", "beta", "gamma", "delta", "epsilon", "zeta")

    first = watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=2))
    assert len(first.results) == 2

    for _ in range(2):
        again = watch(
            git_repo,
            mock_provider(),
            make_config(git_repo),
            WatchOptions(max_files=2, resume=first.run_id),
        )
        assert len(again.results) == 2, "the budget belongs to the run"

    branches = run_git(git_repo, "branch", "--list", "relic/*").stdout.split()
    assert len(branches) == 2


def test_raising_the_cap_on_a_resume_is_how_you_go_further(git_repo: Path) -> None:
    seed(git_repo, "alpha", "beta", "gamma", "delta")

    first = watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=2))
    resumed = watch(
        git_repo,
        mock_provider(),
        make_config(git_repo),
        WatchOptions(max_files=3, resume=first.run_id),
    )

    assert len(resumed.results) == 3
    assert resumed.max_files == 3


def test_a_file_that_errored_is_tried_again_on_resume(git_repo: Path) -> None:
    """A transient failure must not become a permanent skip reported as success."""
    seed(git_repo, "alpha")
    config = make_config(git_repo)

    failed = watch(git_repo, BrokenProvider(), config, WatchOptions(max_files=1))
    assert failed.results[0].outcome is Outcome.ERROR

    resumed = watch(
        git_repo, mock_provider(), config, WatchOptions(max_files=1, resume=failed.run_id)
    )

    assert len(resumed.results) == 1, "the retry replaces the error, it does not sit beside it"
    assert resumed.results[0].outcome is Outcome.REFACTORED


def test_a_resume_refuses_a_checkout_that_has_moved(git_repo: Path) -> None:
    """Otherwise the rest of the run branches off whatever the first half left."""
    seed(git_repo, "alpha", "beta")
    first = watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=1))
    run_git(git_repo, "checkout", "-b", "somewhere-else")

    with pytest.raises(WatchError, match="started on main"):
        watch(
            git_repo,
            mock_provider(),
            make_config(git_repo),
            WatchOptions(max_files=2, resume=first.run_id),
        )


def test_the_ledger_records_the_branch_the_run_started_on(git_repo: Path) -> None:
    seed(git_repo, "alpha")

    ledger = watch(git_repo, mock_provider(), make_config(git_repo), WatchOptions(max_files=1))

    assert ledger.base_branch == "main"
    assert RunLedger.load(ledger.path).base_branch == "main"
