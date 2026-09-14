"""Static measurement of a Python file.

Everything here is a number the agent can act on and a reader can check: how
tangled the control flow is, how big the file is, what it defines, and whether
anything already tests it.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from pathlib import Path

from radon.complexity import cc_visit
from radon.raw import analyze

__all__ = ["FileMetrics", "complexity_of", "find_test_files", "measure", "measure_source"]


@dataclass(frozen=True)
class FileMetrics:
    """What one file looks like from the outside."""

    lines: int
    logical_lines: int
    complexity: int
    max_block_complexity: int
    functions: int
    classes: int
    parseable: bool = True

    @property
    def has_symbols(self) -> bool:
        return self.functions > 0 or self.classes > 0


def complexity_of(source: str) -> int:
    """Total cyclomatic complexity across every block in the source.

    Returns 0 for source that does not parse, because an unparseable file is
    not a refactor candidate.
    """
    try:
        return sum(block.complexity for block in cc_visit(source))
    except (SyntaxError, ValueError):
        return 0


def measure_source(source: str) -> FileMetrics:
    """Measure source text. Never raises: bad input becomes `parseable=False`."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return FileMetrics(
            lines=len(source.splitlines()),
            logical_lines=0,
            complexity=0,
            max_block_complexity=0,
            functions=0,
            classes=0,
            parseable=False,
        )

    functions = sum(
        1 for node in tree.body if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
    )
    classes = sum(1 for node in tree.body if isinstance(node, ast.ClassDef))

    try:
        blocks = cc_visit(source)
        raw = analyze(source)
        logical_lines = raw.lloc
    except (SyntaxError, ValueError):
        blocks, logical_lines = [], 0

    return FileMetrics(
        lines=len(source.splitlines()),
        logical_lines=logical_lines,
        complexity=sum(block.complexity for block in blocks),
        max_block_complexity=max((block.complexity for block in blocks), default=0),
        functions=functions,
        classes=classes,
    )


def measure(path: Path) -> FileMetrics:
    """Measure a file on disk. An unreadable file measures as unparseable."""
    try:
        source = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return FileMetrics(
            lines=0,
            logical_lines=0,
            complexity=0,
            max_block_complexity=0,
            functions=0,
            classes=0,
            parseable=False,
        )
    return measure_source(source)


def find_test_files(path: Path, root: Path) -> list[Path]:
    """Existing test files that plausibly cover `path`.

    Checks the four conventions that actually occur in Python repos: a sibling
    `test_<name>.py` or `<name>_test.py`, and the same two under a top-level
    `tests/` directory at any depth.
    """
    stem = path.stem
    candidates = [
        path.with_name(f"test_{stem}.py"),
        path.with_name(f"{stem}_test.py"),
    ]
    tests_dir = root / "tests"
    if tests_dir.is_dir():
        candidates.extend(tests_dir.rglob(f"test_{stem}.py"))
        candidates.extend(tests_dir.rglob(f"{stem}_test.py"))
    return [candidate for candidate in candidates if candidate.is_file()]
