"""The run ledger.

An unattended run has to be answerable afterwards: what it looked at, what it
did, what it refused to do and on what evidence. The ledger is that record, and
it is also what makes a run resumable, because a run that dies partway through
should not redo work it already paid for.

It is rewritten after every file rather than at the end, and rewritten
atomically, so killing a run mid-file leaves a readable ledger rather than a
truncated one.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from relic.models import FileResult, Outcome, Usage

LEDGER_DIR = Path(".relic/runs")
LEDGER_VERSION = 1

# How many times one file may be attempted across a run and its resumes.
# One retry, because a file that fails the same way twice is not transient,
# and a file retried forever holds the last budget slot forever and starves
# everything ranked behind it.
MAX_FILE_ATTEMPTS = 2


def new_run_id(now: datetime | None = None) -> str:
    """A sortable, unique id. Time first so `ls` orders runs by when they ran."""
    stamp = (now or datetime.now(UTC)).strftime("%Y%m%d-%H%M%S")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


@dataclass
class RunLedger:
    """Everything one unattended run did, and where it wrote it down."""

    run_id: str
    root: str
    provider: str
    model: str
    started_at: str
    path: Path
    dry_run: bool = False
    max_files: int = 0
    considered: int = 0
    base_branch: str = ""
    finished_at: str | None = None
    results: list[FileResult] = field(default_factory=list)

    @property
    def completed_paths(self) -> set[str]:
        """Files this run reached a verdict on that is worth keeping.

        An error is not one of those, the first time. A commit hook that
        rejected the write, a full disk, a dropped connection: the file was
        never decided, and a resume that skips it makes the failure permanent
        and then reports full success.

        The second time it is. An error costs a queue slot and a budget slot
        whether or not it produced anything, so a file that keeps failing would
        otherwise re-take the last slot on every resume and nothing ranked
        behind it would ever be reached.
        """
        return {
            result.path
            for result in self.results
            if result.outcome is not Outcome.ERROR or result.attempts >= MAX_FILE_ATTEMPTS
        }

    @property
    def total_usage(self) -> Usage:
        total = Usage()
        for result in self.results:
            total = total + result.usage
        return total

    def counts(self) -> dict[str, int]:
        """How many files ended in each outcome, in a stable order."""
        tally = dict.fromkeys((outcome.value for outcome in Outcome), 0)
        for result in self.results:
            tally[result.outcome.value] += 1
        return tally

    @property
    def refactored(self) -> list[FileResult]:
        return [r for r in self.results if r.outcome.is_success]

    def record(self, result: FileResult) -> None:
        """Store a verdict and persist immediately.

        A retried file replaces its earlier entry, so the ledger stays one
        verdict per file, carrying the attempt count forward. Every attempt is
        in the JSON log either way.
        """
        previous = next((r for r in self.results if r.path == result.path), None)
        if previous is not None:
            result = replace(result, attempts=previous.attempts + 1)
        self.results = [r for r in self.results if r.path != result.path]
        self.results.append(result)
        self.save()

    @property
    def remaining_budget(self) -> int | None:
        """How many more files this run may act on. None means unbounded.

        `max_files` is the cap on the RUN, not on each invocation of it. Read
        per invocation, three resumes of a `--max-files 2` run act on six files
        and open six branches, which is exactly the unbounded cost and blast
        radius the flag exists to stop.

        None rather than zero, because a spent budget and no budget are
        opposite instructions and zero used to mean both.
        """
        if self.max_files <= 0:
            return None
        # Counted against decided files, not against every row. An error is a
        # row the next resume is meant to retry, so charging the budget for it
        # would make the retry impossible on a run that is already at its cap.
        return max(0, self.max_files - len(self.completed_paths))

    @property
    def budget_spent(self) -> bool:
        return self.remaining_budget == 0

    def finish(self) -> None:
        self.finished_at = datetime.now(UTC).isoformat()
        self.save()

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": LEDGER_VERSION,
            "run_id": self.run_id,
            "root": self.root,
            "provider": self.provider,
            "model": self.model,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "dry_run": self.dry_run,
            "max_files": self.max_files,
            "considered": self.considered,
            "base_branch": self.base_branch,
            "counts": self.counts(),
            "usage": self.total_usage.to_dict(),
            "results": [result.to_dict() for result in self.results],
        }

    def save(self) -> None:
        """Write the ledger atomically, so an interrupted run leaves valid JSON."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(self.to_dict(), indent=2) + "\n", encoding="utf-8")
        temporary.replace(self.path)

    @classmethod
    def create(
        cls,
        root: Path,
        provider: str,
        model: str,
        *,
        ledger_dir: Path | None = None,
        dry_run: bool = False,
        max_files: int = 0,
        run_id: str | None = None,
        base_branch: str = "",
    ) -> RunLedger:
        identifier = run_id or new_run_id()
        directory = ledger_dir or (root / LEDGER_DIR)
        return cls(
            run_id=identifier,
            root=str(root),
            provider=provider,
            model=model,
            started_at=datetime.now(UTC).isoformat(),
            path=directory / f"{identifier}.json",
            dry_run=dry_run,
            max_files=max_files,
            base_branch=base_branch,
        )

    @classmethod
    def load(cls, path: Path) -> RunLedger:
        """Read a ledger back. Raises FileNotFoundError when it is not there."""
        data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
        return cls(
            run_id=str(data["run_id"]),
            root=str(data.get("root", "")),
            provider=str(data.get("provider", "")),
            model=str(data.get("model", "")),
            started_at=str(data.get("started_at", "")),
            path=path,
            dry_run=bool(data.get("dry_run", False)),
            max_files=int(data.get("max_files", 0)),
            considered=int(data.get("considered", 0)),
            base_branch=str(data.get("base_branch", "")),
            finished_at=data.get("finished_at"),
            results=[FileResult.from_dict(item) for item in data.get("results", [])],
        )


def ledger_path(root: Path, run_id: str, ledger_dir: Path | None = None) -> Path:
    return (ledger_dir or (root / LEDGER_DIR)) / f"{run_id}.json"


def list_runs(root: Path, ledger_dir: Path | None = None) -> list[Path]:
    """Every ledger under `root`, newest first."""
    directory = ledger_dir or (root / LEDGER_DIR)
    if not directory.is_dir():
        return []
    return sorted(directory.glob("*.json"), reverse=True)
