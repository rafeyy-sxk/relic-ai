"""Unattended mode: pick the work, do the work, write down what happened.

`relic watch <repo>` is the whole point of the tool. Nobody chooses the files,
nobody approves each step, and nobody is watching when it decides to skip
something. That places the burden on the guards rather than on an operator:

- it only considers files the scanner ranked, in rank order;
- it stops at `max_files`, which is a cap on the run rather than on each
  invocation of it, so resuming a run cannot re-arm its budget;
- it refuses to start on a dirty tree, or on a branch a previous interrupted
  run left behind, rather than discovering either halfway through;
- every file goes through all four gates, and a file that fails any of them is
  left exactly as it was;
- every verdict is written to the ledger as it happens, with the evidence
  behind it, so a run that dies can be read and resumed rather than repeated.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from relic.config import Config
from relic.gitops import current_branch, is_clean, is_repo, relic_branch, repo_root
from relic.ledger import RunLedger, ledger_path
from relic.logging_setup import get_logger
from relic.models import Candidate, FileResult, Outcome
from relic.pipeline import PipelineOptions, refactor_file
from relic.providers.base import Provider
from relic.scanner import scan

logger = get_logger(__name__)

ProgressCallback = Callable[[FileResult], None]


class WatchError(RuntimeError):
    """The run cannot safely start."""


@dataclass(frozen=True)
class WatchOptions:
    """The limits an unattended run operates under."""

    max_files: int | None = None
    dry_run: bool = False
    resume: str | None = None
    ledger_dir: Path | None = None
    run_id: str | None = None


def watch(
    root: Path,
    provider: Provider,
    config: Config,
    options: WatchOptions | None = None,
    on_result: ProgressCallback | None = None,
) -> RunLedger:
    """Work through a repository unattended and return the run's ledger.

    Raises:
        WatchError: the repository is not safe to start on.
    """
    opts = options or WatchOptions()
    root = root.resolve()
    if not root.is_dir():
        raise WatchError(f"{root} is not a directory")

    repo = repo_root(root) if is_repo(root) else None
    base_branch = ""
    if repo is not None and not opts.dry_run:
        if not is_clean(repo):
            raise WatchError(
                f"{repo} has uncommitted tracked changes. Commit or stash them so each "
                f"result lands on a clean branch."
            )
        stranded = relic_branch(repo, config.run.branch_prefix)
        if stranded:
            raise WatchError(
                f"the checkout is on {stranded}, which Relic created. A previous run was "
                f"interrupted before it could return. Check out your own branch first, so "
                f"this run does not stack its branches on that one."
            )
        base_branch = current_branch(repo)

    ledger = _open_ledger(root, provider, config, opts, base_branch)
    _refuse_a_moved_checkout(ledger, opts, base_branch)
    already_done = ledger.completed_paths

    candidates = scan(root, config.scanner)
    ledger.considered = len(candidates)
    queue = _queue(candidates, already_done, ledger.remaining_budget)

    logger.info(
        "run started",
        extra={
            "run_id": ledger.run_id,
            "provider": provider.name,
            "model": provider.model,
            "considered": len(candidates),
            "queued": len(queue),
            "dry_run": opts.dry_run,
        },
    )
    ledger.save()

    pipeline_options = PipelineOptions(dry_run=opts.dry_run)
    for candidate in queue:
        result = refactor_file(
            candidate.path, provider, config, repo=repo, options=pipeline_options
        )
        ledger.record(result)
        logger.info(
            "file finished",
            extra={
                "path": result.path,
                "outcome": result.outcome.value,
                "detail": result.detail,
                "complexity_before": result.complexity_before,
                "complexity_after": result.complexity_after,
                "mutation": result.mutation.summary if result.mutation else "not run",
                "branch": result.branch,
            },
        )
        if on_result is not None:
            on_result(result)
        if result.outcome is Outcome.ERROR and repo is not None and not is_clean(repo):
            logger.error("stopping: the tree is dirty after an error", extra={"path": result.path})
            break

    ledger.finish()
    logger.info("run finished", extra={"run_id": ledger.run_id, **ledger.counts()})
    if repo is not None and base_branch and current_branch(repo) != base_branch:
        # Every write path restores the checkout, so reaching here means one of
        # them could not. It is the operator's tree; say so rather than exit 0.
        logger.error(
            "the checkout did not come back",
            extra={"expected": base_branch, "actual": current_branch(repo)},
        )
    return ledger


def _open_ledger(
    root: Path, provider: Provider, config: Config, options: WatchOptions, base_branch: str
) -> RunLedger:
    """Resume the named run, or start a new one."""
    if options.resume:
        path = ledger_path(root, options.resume, options.ledger_dir)
        if not path.is_file():
            raise WatchError(f"No ledger for run {options.resume} at {path}")
        ledger = RunLedger.load(path)
        ledger.finished_at = None
        # A cap given on the resume is the operator changing the run's budget
        # on purpose. Without one the run keeps the budget it was started with.
        if options.max_files is not None:
            ledger.max_files = options.max_files
        logger.info(
            "resuming run",
            extra={
                "run_id": ledger.run_id,
                "already_done": len(ledger.results),
                "budget_left": ledger.remaining_budget,
            },
        )
        return ledger

    return RunLedger.create(
        root,
        provider.name,
        provider.model,
        ledger_dir=options.ledger_dir,
        dry_run=options.dry_run,
        max_files=options.max_files if options.max_files is not None else config.run.max_files,
        run_id=options.run_id,
        base_branch=base_branch,
    )


def _refuse_a_moved_checkout(ledger: RunLedger, options: WatchOptions, base_branch: str) -> None:
    """A resume has to start where the original run started.

    Otherwise the second half of the run branches off whatever the first half
    left behind, and every later branch carries a foreign file's diff. Ledgers
    written before this was recorded have no base branch and are not checked.

    Raises:
        WatchError: the checkout has moved since the run began.
    """
    if not options.resume or not ledger.base_branch or not base_branch:
        return
    if ledger.base_branch != base_branch:
        raise WatchError(
            f"run {ledger.run_id} started on {ledger.base_branch} and the checkout is now "
            f"on {base_branch}. Resuming here would branch the rest of the run off the "
            f"wrong place. Run: git checkout {ledger.base_branch}"
        )


def _queue(
    candidates: list[Candidate], already_done: set[str], budget: int | None
) -> list[Candidate]:
    """Rank order, minus anything already decided, capped at what is left."""
    remaining = [c for c in candidates if str(c.path) not in already_done]
    return remaining if budget is None else remaining[:budget]
