"""Value types shared across the agent.

Everything here is immutable and JSON round-trippable, because the run ledger
and the eval records are written to disk and read back by a later process.
"""

from __future__ import annotations

import enum
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# A generated suite that kills fewer than this share of mutants is treated as
# decorative rather than protective. Overridable via relic.toml.
DEFAULT_MIN_MUTATION_SCORE = 0.70


class Outcome(enum.StrEnum):
    """Why a file ended where it did. Every value is a terminal state."""

    REFACTORED = "refactored"
    SKIPPED_SAFETY_NET = "skipped_safety_net"
    SKIPPED_VACUOUS_TESTS = "skipped_vacuous_tests"
    SKIPPED_VERIFICATION = "skipped_verification"
    SKIPPED_NO_IMPROVEMENT = "skipped_no_improvement"
    ERROR = "error"

    @property
    def is_success(self) -> bool:
        return self is Outcome.REFACTORED

    @property
    def touched_the_repo(self) -> bool:
        """True only for outcomes that are allowed to modify the target repo."""
        return self is Outcome.REFACTORED


@dataclass(frozen=True)
class Candidate:
    """A file the scanner thinks is worth an agent's attention, and why."""

    path: Path
    lines: int
    complexity: int
    functions: int
    classes: int
    has_tests: bool
    score: float
    reasons: tuple[str, ...] = ()
    # The worst single block carries 1.5x of the score and was visible nowhere.
    max_block_complexity: int = 0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["path"] = str(self.path)
        data["reasons"] = list(self.reasons)
        return data


@dataclass(frozen=True)
class TestRun:
    """The result of executing a pytest suite once, in a sandbox.

    `timed_out` is kept apart from `passed` on purpose. A suite that hangs has
    not demonstrated anything, in either direction, and the mutation guard
    needs to be able to tell that from a suite that noticed a defect.
    """

    passed: bool
    returncode: int
    collected: int
    failed: int
    duration_s: float
    output: str = ""
    timed_out: bool = False

    @property
    def summary(self) -> str:
        if self.timed_out:
            return "timed out"
        if self.returncode == _PYTEST_NO_TESTS_COLLECTED:
            return "no tests collected"
        state = "passed" if self.passed else "failed"
        return f"{self.collected} collected, {self.failed} failed ({state})"


# pytest exits 5 when it collects nothing; that is a vacuous suite, not a pass.
_PYTEST_NO_TESTS_COLLECTED = 5


@dataclass(frozen=True)
class MutationReport:
    """How many planted defects the generated suite actually caught.

    `total` counts the mutants the suite was actually able to judge. A mutant
    whose run timed out is counted in `timed_out` and left out of `total`,
    because a hang is a mutant the suite provably never evaluated and banking
    it as a kill inflates the score of exactly the weak suites this gate exists
    to reject.
    """

    total: int
    killed: int
    survivors: tuple[str, ...] = ()
    timed_out: int = 0

    @property
    def planted(self) -> int:
        return self.total + self.timed_out

    @property
    def judged_enough(self) -> bool:
        """Whether enough of the planted defects were actually evaluated.

        Excluding timed-out mutants from the score is right, and on its own it
        opens the door the other way: eleven of twelve hanging and the twelfth
        killed is 100%, which would clear any threshold on a sample of one. At
        least half the planted defects have to have been judged for the share
        to mean anything.
        """
        return self.planted > 0 and self.total * 2 >= self.planted

    @property
    def score(self) -> float:
        """Share of mutants the suite detected. No sample means no evidence."""
        if self.total == 0 or not self.judged_enough:
            return 0.0
        return self.killed / self.total

    @property
    def summary(self) -> str:
        text = f"{self.killed}/{self.total} mutants killed ({self.score:.0%})"
        if self.timed_out:
            text += f", {self.timed_out} of {self.planted} timed out and were not judged"
        if self.planted and not self.judged_enough:
            text += "; too few were judged to score"
        return text

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": self.total,
            "killed": self.killed,
            "score": round(self.score, 4),
            "survivors": list(self.survivors),
            "timed_out": self.timed_out,
        }


@dataclass(frozen=True)
class Usage:
    """Token spend for one provider call. Offline providers report zeros."""

    prompt_tokens: int = 0
    completion_tokens: int = 0

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    def __add__(self, other: Usage) -> Usage:
        return Usage(
            prompt_tokens=self.prompt_tokens + other.prompt_tokens,
            completion_tokens=self.completion_tokens + other.completion_tokens,
        )

    def to_dict(self) -> dict[str, int]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


@dataclass(frozen=True)
class FileResult:
    """The complete record of one file passing through the pipeline.

    This is what lands in the run ledger and in the eval records, so it carries
    the evidence for its own verdict rather than a bare verdict.
    """

    path: str
    outcome: Outcome
    detail: str
    provider: str
    model: str
    lines_before: int = 0
    lines_after: int = 0
    complexity_before: int = 0
    complexity_after: int = 0
    tests_generated: int = 0
    safety_net_passed: bool = False
    mutation: MutationReport | None = None
    verification_passed: bool = False
    branch: str | None = None
    usage: Usage = field(default_factory=Usage)
    wall_time_s: float = 0.0
    evidence: dict[str, str] = field(default_factory=dict)
    # How many times this run has taken this file through the pipeline. Only an
    # error is ever retried, and only once; see `RunLedger.completed_paths`.
    attempts: int = 1

    @property
    def complexity_delta(self) -> int:
        return self.complexity_after - self.complexity_before

    @property
    def lines_delta(self) -> int:
        return self.lines_after - self.lines_before

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "outcome": self.outcome.value,
            "detail": self.detail,
            "provider": self.provider,
            "model": self.model,
            "lines_before": self.lines_before,
            "lines_after": self.lines_after,
            "complexity_before": self.complexity_before,
            "complexity_after": self.complexity_after,
            "tests_generated": self.tests_generated,
            "safety_net_passed": self.safety_net_passed,
            "mutation": self.mutation.to_dict() if self.mutation else None,
            "verification_passed": self.verification_passed,
            "branch": self.branch,
            "usage": self.usage.to_dict(),
            "wall_time_s": round(self.wall_time_s, 3),
            "evidence": self.evidence,
            "attempts": self.attempts,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> FileResult:
        mutation_data = data.get("mutation")
        mutation = (
            MutationReport(
                total=int(mutation_data["total"]),
                killed=int(mutation_data["killed"]),
                survivors=tuple(mutation_data.get("survivors", ())),
                timed_out=int(mutation_data.get("timed_out", 0)),
            )
            if mutation_data
            else None
        )
        usage_data = data.get("usage") or {}
        return cls(
            path=data["path"],
            outcome=Outcome(data["outcome"]),
            detail=data.get("detail", ""),
            provider=data.get("provider", ""),
            model=data.get("model", ""),
            lines_before=int(data.get("lines_before", 0)),
            lines_after=int(data.get("lines_after", 0)),
            complexity_before=int(data.get("complexity_before", 0)),
            complexity_after=int(data.get("complexity_after", 0)),
            tests_generated=int(data.get("tests_generated", 0)),
            safety_net_passed=bool(data.get("safety_net_passed", False)),
            mutation=mutation,
            verification_passed=bool(data.get("verification_passed", False)),
            branch=data.get("branch"),
            usage=Usage(
                prompt_tokens=int(usage_data.get("prompt_tokens", 0)),
                completion_tokens=int(usage_data.get("completion_tokens", 0)),
            ),
            wall_time_s=float(data.get("wall_time_s", 0.0)),
            evidence=dict(data.get("evidence") or {}),
            attempts=int(data.get("attempts", 1)),
        )
