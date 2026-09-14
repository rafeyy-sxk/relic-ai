"""Reporting on providers, and retiring the ones that do not earn their place.

Measuring a model is only half of it. The other half is acting on the
measurement, and doing that by hand means it never happens. So the scorecard
also enforces: a provider whose success rate falls below the configured
threshold, on enough samples to mean something, is switched off in `relic.toml`
with the date, the metric, the value and the threshold written next to it.

`relic scorecard --why <provider>` prints that record back. Nothing is deleted
and nothing is hidden, so a decision can be read, argued with, and reversed by
setting `enabled = true`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from relic.config import Config, ProviderConfig
from relic.evaluator import EvalRecord, load_records
from relic.logging_setup import get_logger
from relic.models import Outcome, Usage

logger = get_logger(__name__)

ACTION_DISABLED = "disabled"
METRIC_SUCCESS_RATE = "success_rate"


@dataclass(frozen=True)
class ProviderScore:
    """One provider's corpus run, reduced to the numbers that decide its fate."""

    provider: str
    model: str
    run_at: str
    attempted: int
    outcomes: dict[str, int]
    tests_generated: int
    mutation_scores: tuple[float, ...]
    complexity_before: int
    complexity_after: int
    lines_before: int
    lines_after: int
    wall_time_s: float
    usage: Usage

    @property
    def refactored(self) -> int:
        return self.outcomes.get(Outcome.REFACTORED.value, 0)

    @property
    def success_rate(self) -> float:
        """Share of corpus files that cleared every gate."""
        return self.refactored / self.attempted if self.attempted else 0.0

    @property
    def safety_net_rate(self) -> float:
        """Share whose generated tests passed on the original file."""
        if not self.attempted:
            return 0.0
        failed = self.outcomes.get(Outcome.SKIPPED_SAFETY_NET.value, 0)
        errors = self.outcomes.get(Outcome.ERROR.value, 0)
        return (self.attempted - failed - errors) / self.attempted

    @property
    def mean_mutation_score(self) -> float:
        """Average share of planted defects the generated suites caught."""
        if not self.mutation_scores:
            return 0.0
        return sum(self.mutation_scores) / len(self.mutation_scores)

    @property
    def complexity_delta(self) -> int:
        return self.complexity_after - self.complexity_before

    @property
    def lines_delta(self) -> int:
        return self.lines_after - self.lines_before


def score(record: EvalRecord) -> ProviderScore:
    """Reduce one eval record to a comparable row."""
    outcomes: dict[str, int] = dict.fromkeys((o.value for o in Outcome), 0)
    mutation_scores = []
    complexity_before = complexity_after = lines_before = lines_after = tests = 0
    usage = Usage()

    for result in record.results:
        outcomes[result.outcome.value] += 1
        tests += result.tests_generated
        usage = usage + result.usage
        if result.mutation is not None and result.mutation.total:
            mutation_scores.append(result.mutation.score)
        if result.outcome.is_success:
            complexity_before += result.complexity_before
            complexity_after += result.complexity_after
            lines_before += result.lines_before
            lines_after += result.lines_after

    return ProviderScore(
        provider=record.provider,
        model=record.model,
        run_at=record.run_at,
        attempted=len(record.results),
        outcomes=outcomes,
        tests_generated=tests,
        mutation_scores=tuple(mutation_scores),
        complexity_before=complexity_before,
        complexity_after=complexity_after,
        lines_before=lines_before,
        lines_after=lines_after,
        wall_time_s=record.wall_time_s,
        usage=usage,
    )


def load_scores(results_dir: Path) -> list[ProviderScore]:
    """Every stored record, scored, best success rate first."""
    scores = [score(record) for record in load_records(results_dir)]
    scores.sort(key=lambda s: (-s.success_rate, -s.mean_mutation_score, s.provider))
    return scores


def best_per_provider(scores: list[ProviderScore]) -> list[ProviderScore]:
    """One row per provider: its strongest model.

    A provider is judged on the best it can do, so one weak model does not
    retire an adapter whose other models are fine.
    """
    best: dict[str, ProviderScore] = {}
    for row in scores:
        current = best.get(row.provider)
        if current is None or row.success_rate > current.success_rate:
            best[row.provider] = row
    return [best[name] for name in sorted(best)]


@dataclass(frozen=True)
class Decision:
    """A provider being switched off, and the evidence for it."""

    provider: str
    action: str
    metric: str
    value: float
    threshold: float
    samples: int
    date: str
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "date": self.date,
            "action": self.action,
            "metric": self.metric,
            "value": round(self.value, 4),
            "threshold": self.threshold,
            "samples": self.samples,
            "reason": self.reason,
        }


def apply_thresholds(
    config: Config, scores: list[ProviderScore], *, now: datetime | None = None
) -> list[Decision]:
    """Disable any provider that failed the bar, and write the reason down.

    A provider is only judged once it has enough samples, so a short run cannot
    retire a model on two files. Providers already disabled are left alone.
    """
    stamp = (now or datetime.now(UTC)).date().isoformat()
    threshold = config.eval.min_success_rate
    minimum_samples = config.eval.min_samples
    decisions: list[Decision] = []

    for row in best_per_provider(scores):
        existing = config.provider(row.provider)
        if not existing.enabled:
            continue
        if row.attempted < minimum_samples:
            continue
        if row.success_rate >= threshold:
            continue

        decision = Decision(
            provider=row.provider,
            action=ACTION_DISABLED,
            metric=METRIC_SUCCESS_RATE,
            value=row.success_rate,
            threshold=threshold,
            samples=row.attempted,
            date=stamp,
            reason=(
                f"best model {row.model}: {row.refactored} of {row.attempted} corpus "
                f"files cleared every gate ({row.success_rate:.0%}), below the "
                f"{threshold:.0%} threshold."
            ),
        )
        config.providers[row.provider] = ProviderConfig(
            name=row.provider,
            enabled=False,
            model=existing.model or row.model,
            base_url=existing.base_url,
            decisions=(*existing.decisions, decision.to_dict()),
        )
        decisions.append(decision)
        logger.info(
            "provider disabled by the numbers",
            extra={
                "provider": row.provider,
                "success_rate": round(row.success_rate, 4),
                "threshold": threshold,
            },
        )

    if decisions:
        config.save()
    return decisions


def explain(config: Config, provider: str) -> str:
    """Print back every recorded decision about one provider."""
    entry = config.provider(provider)
    state = "enabled" if entry.enabled else "disabled"
    lines = [f"{provider} is currently {state}."]
    if entry.model:
        lines.append(f"  model: {entry.model}")
    if not entry.decisions:
        lines.append("  No threshold decisions are recorded for this provider.")
        return "\n".join(lines)

    lines.append("")
    lines.append("  Recorded decisions, newest last:")
    for record in entry.decisions:
        lines.append(
            f"    {record.get('date', '?')}  {record.get('action', '?')}  "
            f"{record.get('metric', '?')}={record.get('value', '?')} "
            f"threshold={record.get('threshold', '?')} "
            f"samples={record.get('samples', '?')}"
        )
        reason = record.get("reason")
        if reason:
            lines.append(f"      {reason}")
    lines.append("")
    lines.append(f"  To put it back: set enabled = true under [providers.{provider}].")
    return "\n".join(lines)
