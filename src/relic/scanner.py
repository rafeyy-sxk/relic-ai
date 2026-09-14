"""Deciding where an agent is worth pointing.

The agent has to pick its own targets, so the ranking has to be something a
human can read and disagree with. It is a weighted sum of three measurable
things, and every candidate carries the reasons it scored what it did.

    score = 3.0 * total cyclomatic complexity
          + 1.5 * the worst single function's complexity
          + 0.1 * lines
          + 30  if nothing tests this file yet

Complexity dominates because branching is what a refactor can actually remove
and what a characterization test is most likely to catch a change in. The worst
single block is scored separately so that one 20-branch function outranks
twenty trivial ones summing to the same total. Untested files get a flat bonus
because they are where a generated safety net adds something that was not there.

Files are rejected outright when there is nothing to do (no functions or
classes), when the file does not parse, or when it is longer than the
configured limit, because a file that does not fit in a prompt comes back
truncated.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from relic.analysis import find_test_files, measure
from relic.config import ScannerConfig
from relic.logging_setup import get_logger
from relic.models import Candidate

logger = get_logger(__name__)

WEIGHT_TOTAL_COMPLEXITY = 3.0
WEIGHT_WORST_BLOCK = 1.5
WEIGHT_LINES = 0.1
BONUS_UNTESTED = 30.0

SKIP_FILENAMES = frozenset({"setup.py", "conftest.py", "__init__.py", "__main__.py"})


def _is_excluded(path: Path, root: Path, exclude: Iterable[str]) -> bool:
    relative = path.relative_to(root).as_posix()
    parts = set(path.relative_to(root).parts)
    for pattern in exclude:
        if pattern in parts or relative.startswith(f"{pattern}/") or relative == pattern:
            return True
    return False


def _looks_like_a_test(path: Path) -> bool:
    return path.stem.startswith("test_") or path.stem.endswith("_test")


def score_candidate(path: Path, root: Path, config: ScannerConfig) -> tuple[Candidate | None, str]:
    """Score one file. Returns `(None, reason)` when it is not a candidate."""
    metrics = measure(path)
    if not metrics.parseable:
        return None, "does not parse"
    if not metrics.has_symbols:
        return None, "defines no functions or classes"
    if metrics.lines > config.max_file_lines:
        return None, f"{metrics.lines} lines exceeds max_file_lines={config.max_file_lines}"
    if metrics.complexity < config.min_complexity:
        return None, (
            f"complexity {metrics.complexity} below min_complexity={config.min_complexity}"
        )

    has_tests = bool(find_test_files(path, root))
    score = (
        WEIGHT_TOTAL_COMPLEXITY * metrics.complexity
        + WEIGHT_WORST_BLOCK * metrics.max_block_complexity
        + WEIGHT_LINES * metrics.lines
        + (0.0 if has_tests else BONUS_UNTESTED)
    )
    reasons = [
        f"complexity {metrics.complexity}",
        f"worst block {metrics.max_block_complexity}",
        f"{metrics.lines} lines",
        "already tested" if has_tests else "no tests found",
    ]
    candidate = Candidate(
        path=path,
        lines=metrics.lines,
        complexity=metrics.complexity,
        functions=metrics.functions,
        classes=metrics.classes,
        has_tests=has_tests,
        score=round(score, 2),
        reasons=tuple(reasons),
        max_block_complexity=metrics.max_block_complexity,
    )
    return candidate, "candidate"


def scan(root: Path, config: ScannerConfig, limit: int | None = None) -> list[Candidate]:
    """Rank every eligible Python file under `root`, best target first.

    Ties break on path so that two runs over an unchanged tree pick the same
    files in the same order.
    """
    root = root.resolve()
    candidates: list[Candidate] = []
    for path in sorted(root.rglob("*.py")):
        if not path.is_file():
            continue
        if path.name in SKIP_FILENAMES or _looks_like_a_test(path):
            continue
        if _is_excluded(path, root, config.exclude):
            continue
        candidate, reason = score_candidate(path, root, config)
        if candidate is None:
            logger.debug("skipped candidate", extra={"path": str(path), "reason": reason})
            continue
        candidates.append(candidate)

    candidates.sort(key=lambda c: (-c.score, c.path.as_posix()))
    return candidates[:limit] if limit is not None else candidates
