"""Structured logging.

An unattended agent is only auditable if every decision it made is recoverable
after the fact, so every `relic watch` run writes newline-delimited JSON to
`.relic/logs/<run-id>.jsonl` alongside whatever it prints to the console. The
single-file commands are interactive and log to the console only: a file
handler is opened when, and only when, a run id is supplied.
"""

from __future__ import annotations

import json
import logging
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

LOG_DIR = Path(".relic/logs")
_RESERVED = frozenset(logging.LogRecord("", 0, "", 0, "", None, None).__dict__)


class JsonFormatter(logging.Formatter):
    """Render a record as one JSON object, keeping any extra= fields."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        payload.update(_extras(record))
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class ConsoleFormatter(logging.Formatter):
    """Short human-readable lines for the terminal, carrying their extra fields.

    The message alone is a label: five repetitions of "skipped candidate" say
    nothing about which file or why, and the reason is the whole point of the
    line. The JSON handler already kept them; this one dropped them.
    """

    def format(self, record: logging.LogRecord) -> str:
        line = f"{record.levelname[0]} {record.getMessage()}"
        extras = " ".join(f"{key}={value}" for key, value in _extras(record).items())
        return f"{line}  {extras}" if extras else line


def setup_logging(
    level: str = "INFO",
    *,
    run_id: str | None = None,
    log_dir: Path | None = None,
    quiet: bool = False,
    console_level: str | None = None,
) -> Path | None:
    """Configure the `relic` logger. Returns the JSON log path, if one is open.

    Console output goes to stderr so that machine-readable command output on
    stdout stays pipeable. `console_level` raises the bar for the console only,
    which is how an unattended run keeps its full trace in the JSON log without
    interleaving it with the per-file lines a person is reading.
    """
    logger = logging.getLogger("relic")
    logger.setLevel(_level(level))
    logger.handlers.clear()
    logger.propagate = False

    if not quiet:
        console = logging.StreamHandler(sys.stderr)
        console.setFormatter(ConsoleFormatter())
        console.setLevel(_level(console_level) if console_level else logging.NOTSET)
        logger.addHandler(console)

    if run_id is None:
        return None

    directory = log_dir or LOG_DIR
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{run_id}.jsonl"
    file_handler = logging.FileHandler(path, encoding="utf-8")
    file_handler.setFormatter(JsonFormatter())
    logger.addHandler(file_handler)
    return path


def _extras(record: logging.LogRecord) -> dict[str, Any]:
    """The fields a caller passed through `extra=`, and nothing else."""
    return {
        key: value
        for key, value in record.__dict__.items()
        if key not in _RESERVED and not key.startswith("_")
    }


def _level(name: str) -> int:
    """Resolve a level name, defaulting to INFO for anything unrecognised."""
    resolved = getattr(logging, name.upper(), logging.INFO)
    return resolved if isinstance(resolved, int) else logging.INFO


def get_logger(name: str) -> logging.Logger:
    """Return a child of the `relic` logger."""
    suffix = name.removeprefix("relic.")
    return logging.getLogger(f"relic.{suffix}" if suffix else "relic")
