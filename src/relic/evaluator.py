"""Measuring whether a model is actually worth using.

The interesting question about an agent is not whether it produces output, it
is whether the output survives a check. Every provider is run over the same
fixed corpus and every run records the same numbers, so two providers can be
compared on evidence rather than on impression.

Each corpus file goes through the real pipeline in dry-run mode, so the eval
measures exactly what a live run would do, including every gate that would have
stopped it, without writing anything.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from relic.config import Config
from relic.logging_setup import get_logger
from relic.models import FileResult, Usage
from relic.pipeline import PipelineOptions, refactor_file
from relic.providers.base import Provider

logger = get_logger(__name__)

RECORD_VERSION = 1


class EvalError(RuntimeError):
    """The evaluation cannot run."""


@dataclass
class EvalRecord:
    """One provider's complete pass over the corpus."""

    provider: str
    model: str
    run_at: str
    corpus: str
    corpus_files: int
    wall_time_s: float = 0.0
    results: list[FileResult] = field(default_factory=list)

    @property
    def usage(self) -> Usage:
        total = Usage()
        for result in self.results:
            total = total + result.usage
        return total

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": RECORD_VERSION,
            "provider": self.provider,
            "model": self.model,
            "run_at": self.run_at,
            "corpus": self.corpus,
            "corpus_files": self.corpus_files,
            "wall_time_s": round(self.wall_time_s, 3),
            "usage": self.usage.to_dict(),
            "results": [result.to_dict() for result in self.results],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EvalRecord:
        return cls(
            provider=str(data["provider"]),
            model=str(data.get("model", "")),
            run_at=str(data.get("run_at", "")),
            corpus=str(data.get("corpus", "")),
            corpus_files=int(data.get("corpus_files", 0)),
            wall_time_s=float(data.get("wall_time_s", 0.0)),
            results=[FileResult.from_dict(item) for item in data.get("results", [])],
        )


def corpus_files(corpus_dir: Path) -> list[Path]:
    """Every module in the corpus, in a fixed order."""
    if not corpus_dir.is_dir():
        raise EvalError(f"No corpus at {corpus_dir}")
    return sorted(p for p in corpus_dir.glob("*.py") if not p.name.startswith("_"))


def run_eval(
    provider: Provider,
    config: Config,
    *,
    corpus_dir: Path | None = None,
    limit: int | None = None,
) -> EvalRecord:
    """Run one provider over the corpus and record what happened.

    Raises:
        EvalError: the corpus is missing or empty.
    """
    directory = corpus_dir or Path(config.eval.corpus_dir)
    files = corpus_files(directory)
    if limit is not None:
        files = files[:limit]
    if not files:
        raise EvalError(f"The corpus at {directory} is empty")

    record = EvalRecord(
        provider=provider.name,
        model=provider.model,
        run_at=datetime.now(UTC).isoformat(),
        corpus=str(directory),
        corpus_files=len(files),
    )
    started = time.monotonic()
    for path in files:
        result = refactor_file(
            path, provider, config, repo=None, options=PipelineOptions(dry_run=True)
        )
        record.results.append(result)
        logger.info(
            "eval file finished",
            extra={
                "provider": provider.name,
                "path": path.name,
                "outcome": result.outcome.value,
                "mutation": result.mutation.summary if result.mutation else "not run",
                "tokens": result.usage.total_tokens,
            },
        )
    record.wall_time_s = time.monotonic() - started
    return record


def model_slug(model: str) -> str:
    """A filesystem-safe form of a model id. Vendors put slashes in them."""
    safe = "".join(char if char.isalnum() or char in "-._" else "-" for char in model)
    return safe.strip("-") or "default"


def record_path(results_dir: Path, provider: str, model: str) -> Path:
    """Where one provider-and-model pair's most recent record lives.

    Keyed on the model as well as the provider so several models from the same
    provider can be compared side by side, which is the usual question: not
    "is Groq any good" but "which of these three is worth the tokens".
    """
    return results_dir / f"{provider}__{model_slug(model)}.json"


def save_record(record: EvalRecord, results_dir: Path) -> Path:
    """Write a record, replacing that provider and model's previous one."""
    results_dir.mkdir(parents=True, exist_ok=True)
    path = record_path(results_dir, record.provider, record.model)
    path.write_text(json.dumps(record.to_dict(), indent=2) + "\n", encoding="utf-8")
    return path


def load_record(path: Path) -> EvalRecord:
    return EvalRecord.from_dict(json.loads(path.read_text(encoding="utf-8")))


def load_records(results_dir: Path) -> list[EvalRecord]:
    """Every stored record, sorted by provider name.

    `evals/results/` is committed and append-only across versions, so a record
    this version cannot read is the expected state rather than an edge case. An
    unreadable one degrades to a missing row; it must not take out `relic
    eval`, `relic scorecard` and `relic scorecard --why` together. `ValueError`
    is the one that used to escape: `Outcome("...")` raises it for an outcome
    name a later version introduced. `AttributeError` is the other: a
    `"results"` that is a string iterates into characters, and a character has
    no `.get`.
    """
    if not results_dir.is_dir():
        return []
    records = []
    for path in sorted(results_dir.glob("*.json")):
        try:
            records.append(load_record(path))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            logger.warning(
                "skipping unreadable record",
                extra={"path": str(path), "error": f"{type(error).__name__}: {error}"},
            )
    return records
