"""Unattended mode: pick the work, do the work, write down what happened.

`relic watch <repo>` is the whole point of the tool. Nobody chooses the files,
nobody approves each step, and nobody is watching when it decides to skip
something. That places the burden on the guards rather than on an operator:

- it only considers files the scanner ranked, in rank order;
- it stops at `max_files`, so one run has a bounded cost and a bounded blast
  radius;
- it refuses a repository with uncommitted tracked changes before it starts,
  rather than discovering it halfway through;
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
from relic.gitops import is_clean, is_repo, repo_root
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
    if repo is not None and not opts.dry_run and not is_clean(repo):
        raise WatchError(
            f"{repo} has uncommitted changes. Commit or stash them so each result "
            f"lands on a clean branch."
        )

    ledger = _open_ledger(root, provider, config, opts)
    already_done = ledger.completed_paths

    max_files = opts.max_files if opts.max_files is not None else config.run.max_files
    candidates = scan(root, config.scanner)
    ledger.considered = len(candidates)
    queue = _queue(candidates, already_done, max_files)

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
    return ledger


def _open_ledger(
    root: Path, provider: Provider, config: Config, options: WatchOptions
) -> RunLedger:
    """Resume the named run, or start a new one."""
    if options.resume:
        path = ledger_path(root, options.resume, options.ledger_dir)
        if not path.is_file():
            raise WatchError(f"No ledger for run {options.resume} at {path}")
        ledger = RunLedger.load(path)
        ledger.finished_at = None
        logger.info(
            "resuming run",
            extra={"run_id": ledger.run_id, "already_done": len(ledger.results)},
        )
        return ledger

    return RunLedger.create(
        root,
        provider.name,
        provider.model,
        ledger_dir=options.ledger_dir,
        dry_run=options.dry_run,
        max_files=options.max_files
        if options.max_files is not None
        else config.run.max_files,
    )


def _queue(
    candidates: list[Candidate], already_done: set[str], max_files: int
) -> list[Candidate]:
    """Rank order, minus anything already decided, capped at max_files."""
    remaining = [c for c in candidates if str(c.path) not in already_done]
    return remaining[:max_files] if max_files > 0 else remaining
