"""Reporting on providers, and retiring the ones that do not earn their place.

Measuring a model is only half of it. The other half is acting on the
measurement, and doing that by hand means it never happens. So the scorecard
also enforces: a provider whose success rate falls below the configured
threshold, on enough samples to mean something, is switched off in `relic.toml`
with the date, the metric, the value and the threshold written next to it.

It acts on the other half of the measurement too. Finding that one model
beats the configured one and then continuing to send every run through the
worse one is not a measurement loop, it is a report. So when a provider's best
model is not the one `relic.toml` names, and the configured model has its own
eval record and scored lower, the configured model is replaced and the reason
is written next to it.

`relic scorecard --why <provider>` prints those records back. Nothing is
deleted and nothing is hidden, so a decision can be read, argued with, and
reversed by hand.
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
ACTION_REENABLED = "re-enabled"
ACTION_MODEL_ADOPTED = "model-adopted"
METRIC_SUCCESS_RATE = "success_rate"

# What a provider's `enabled` becomes after each action. Adopting a model says
# nothing about whether the provider is on, so it keeps whatever it was.
_ENABLED_AFTER = {ACTION_DISABLED: False, ACTION_REENABLED: True}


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
    retire an adapter whose other models are fine. Pass only rows that have
    earned a verdict; see `judgeable`.
    """
    best: dict[str, ProviderScore] = {}
    for row in scores:
        current = best.get(row.provider)
        if current is None or row.success_rate > current.success_rate:
            best[row.provider] = row
    return [best[name] for name in sorted(best)]


def judgeable(scores: list[ProviderScore], minimum_samples: int) -> list[ProviderScore]:
    """The rows with enough samples behind them to mean anything.

    This has to run BEFORE the best model is picked, not after. Picking the
    winner first and then applying the floor to the winner is how a two-file
    smoke run cancels a retirement the full corpus earned: the smoke row wins
    on rate, fails the floor, and the ten-file row that failed the bar is
    discarded with it. Nothing is said, and `--why` reports no decisions.
    """
    return [row for row in scores if row.attempted >= minimum_samples]


@dataclass(frozen=True)
class Decision:
    """A provider being switched off or back on, and the evidence for it."""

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
    """Act on the numbers, in both directions, and write the reason down.

    Disabling only would be a ratchet: a provider that recovers, or one
    switched off on a bad run, stays off until a person happens to notice. So
    a provider Relic disabled is switched back on when it clears the bar again.

    The one thing this never does is re-enable a provider a *person* disabled.
    Relic only reverses its own decisions, identified by a decision record it
    wrote; a provider with `enabled = false` and no such record was turned off
    deliberately and stays off.

    A provider is judged on its best model, and never on fewer than
    `min_samples` files, so a short run cannot retire a model on two files —
    and, because the floor is applied before the best model is chosen, a short
    run cannot rescue one either.

    The model that earned the verdict becomes the configured model. Keeping a
    provider alive on one model's score while every real run goes through a
    different, worse one is the failure this closes.
    """
    stamp = (now or datetime.now(UTC)).date().isoformat()
    threshold = config.eval.min_success_rate
    eligible = judgeable(scores, config.eval.min_samples)
    decisions: list[Decision] = []

    for row in best_per_provider(eligible):
        existing = config.provider(row.provider)
        below = row.success_rate < threshold
        if existing.enabled and below:
            decision = _decide(row, ACTION_DISABLED, threshold, stamp, below=True)
        elif not existing.enabled and not below and _disabled_by_relic(existing):
            decision = _decide(row, ACTION_REENABLED, threshold, stamp, below=False)
        elif existing.enabled and (beaten := _beaten_model(row, eligible, existing.model)):
            decision = _adopt(row, beaten, threshold, stamp)
        else:
            continue

        config.providers[row.provider] = ProviderConfig(
            name=row.provider,
            enabled=_ENABLED_AFTER.get(decision.action, existing.enabled),
            model=_model_after(decision.action, existing.model, row.model),
            base_url=existing.base_url,
            decisions=(*existing.decisions, decision.to_dict()),
        )
        decisions.append(decision)
        logger.info(
            "provider state changed by the numbers",
            extra={
                "provider": row.provider,
                "action": decision.action,
                "model": row.model,
                "success_rate": round(row.success_rate, 4),
                "threshold": threshold,
            },
        )

    if decisions:
        config.save()
    return decisions


def retired_by_relic(config: Config) -> list[str]:
    """Providers Relic switched off itself.

    `relic eval` re-measures these alongside the enabled ones. Without that,
    the re-enable path is unreachable: a disabled provider is excluded from
    every default eval, so its stored record can never improve, so the one
    line `relic scorecard --why` prints — "Relic re-enables it on its own if
    it clears the bar on a later eval" — could not come true without a person
    typing the provider's name.

    A provider a *person* disabled is not in here and is not re-measured. That
    is the same boundary the re-enable itself respects.
    """
    return sorted(
        name
        for name, entry in config.providers.items()
        if not entry.enabled and _disabled_by_relic(entry)
    )


def _disabled_by_relic(entry: ProviderConfig) -> bool:
    """True when the last thing Relic recorded about this provider was a disable."""
    for record in reversed(entry.decisions):
        action = record.get("action")
        if action in (ACTION_DISABLED, ACTION_REENABLED):
            return bool(action == ACTION_DISABLED)
    return False


def _model_after(action: str, configured: str, judged: str) -> str:
    """Which model the provider is configured with after a decision.

    A disable is a decision about the *provider*, not about which model to use,
    so it leaves a deliberate pin alone: writing the judged model there would
    silently hand the operator a model they never chose the moment they set
    `enabled = true` again, with nothing in the reason saying so. A re-enable
    and an adoption are both decisions about the model, and their reasons name
    it.
    """
    if action == ACTION_DISABLED:
        return configured or judged
    return judged


def _beaten_model(
    row: ProviderScore, scores: list[ProviderScore], configured: str
) -> ProviderScore | None:
    """The configured model's own row, when the best model beat it.

    Deliberately conservative. A configured model with no eval record is not
    evidence of anything, so it is left alone rather than replaced on a hunch;
    an unmeasured pin stays pinned and says so by staying.
    """
    if not configured or row.model == configured:
        return None
    current = next(
        (s for s in scores if s.provider == row.provider and s.model == configured), None
    )
    if current is None or row.success_rate <= current.success_rate:
        return None
    return current


def _adopt(row: ProviderScore, beaten: ProviderScore, threshold: float, stamp: str) -> Decision:
    return Decision(
        provider=row.provider,
        action=ACTION_MODEL_ADOPTED,
        metric=METRIC_SUCCESS_RATE,
        value=row.success_rate,
        threshold=threshold,
        samples=row.attempted,
        date=stamp,
        reason=(
            f"{row.model} cleared {row.refactored} of {row.attempted} corpus files "
            f"({row.success_rate:.0%}) against {beaten.model} at "
            f"{beaten.refactored} of {beaten.attempted} ({beaten.success_rate:.0%}), "
            f"so it is now the configured model."
        ),
    )


def _decide(
    row: ProviderScore, action: str, threshold: float, stamp: str, *, below: bool
) -> Decision:
    comparison = "below" if below else "at or above"
    return Decision(
        provider=row.provider,
        action=action,
        metric=METRIC_SUCCESS_RATE,
        value=row.success_rate,
        threshold=threshold,
        samples=row.attempted,
        date=stamp,
        reason=(
            f"best model {row.model}: {row.refactored} of {row.attempted} corpus "
            f"files cleared every gate ({row.success_rate:.0%}), {comparison} the "
            f"{threshold:.0%} threshold."
        ),
    )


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
    if entry.enabled:
        lines.append(
            f"  To switch it off by hand: set enabled = false under [providers.{provider}]."
        )
    else:
        lines.append(f"  To put it back: set enabled = true under [providers.{provider}].")
        lines.append("  Relic re-enables it on its own if it clears the bar on a later eval.")
    return "\n".join(lines)
