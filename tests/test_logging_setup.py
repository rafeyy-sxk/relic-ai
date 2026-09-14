"""Structured logging, because an unattended run has to be readable afterwards."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from relic.logging_setup import get_logger, setup_logging


def test_a_run_id_opens_a_json_log_and_every_field_survives(tmp_path: Path) -> None:
    path = setup_logging("INFO", run_id="20260914-080000-abc", log_dir=tmp_path, quiet=True)
    assert path is not None
    assert path.name == "20260914-080000-abc.jsonl"

    get_logger("relic.test").info("file finished", extra={"outcome": "refactored", "killed": 7})
    logging.getLogger("relic").handlers[-1].flush()

    entry = json.loads(path.read_text().strip())
    assert entry["message"] == "file finished"
    assert entry["level"] == "INFO"
    assert entry["logger"] == "relic.test"
    assert entry["outcome"] == "refactored"
    assert entry["killed"] == 7
    assert entry["ts"].endswith("+00:00")


def test_an_exception_is_captured_in_the_log(tmp_path: Path) -> None:
    path = setup_logging("INFO", run_id="run", log_dir=tmp_path, quiet=True)
    assert path is not None
    try:
        raise ValueError("boom")
    except ValueError:
        get_logger("relic.test").error("it failed", exc_info=True)
    logging.getLogger("relic").handlers[-1].flush()

    entry = json.loads(path.read_text().strip())
    assert "ValueError: boom" in entry["exception"]


def test_without_a_run_id_nothing_is_written(tmp_path: Path) -> None:
    assert setup_logging("INFO", log_dir=tmp_path, quiet=True) is None
    assert list(tmp_path.iterdir()) == []


def test_handlers_are_replaced_rather_than_stacked(tmp_path: Path) -> None:
    setup_logging("INFO", run_id="a", log_dir=tmp_path, quiet=False)
    setup_logging("INFO", run_id="b", log_dir=tmp_path, quiet=False)
    assert len(logging.getLogger("relic").handlers) == 2


def test_console_output_can_be_suppressed(tmp_path: Path) -> None:
    setup_logging("INFO", log_dir=tmp_path, quiet=True)
    assert logging.getLogger("relic").handlers == []


def test_an_unknown_level_falls_back_to_info(tmp_path: Path) -> None:
    setup_logging("NONSENSE", quiet=True)
    assert logging.getLogger("relic").level == logging.INFO


def test_the_logger_name_is_namespaced_once() -> None:
    assert get_logger("relic.scanner").name == "relic.scanner"
    assert get_logger("scanner").name == "relic.scanner"


def test_the_console_can_be_quieter_than_the_file(tmp_path: Path) -> None:
    """An unattended run keeps its full trace without cluttering the terminal."""
    path = setup_logging("INFO", run_id="run", log_dir=tmp_path, console_level="WARNING")
    assert path is not None

    relic_logger = logging.getLogger("relic")
    console, file_handler = relic_logger.handlers
    assert console.level == logging.WARNING
    assert file_handler.level == logging.NOTSET

    get_logger("relic.test").info("routine progress")
    file_handler.flush()
    assert "routine progress" in path.read_text()
