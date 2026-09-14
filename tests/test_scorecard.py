"""Scoring providers, and retiring the ones the numbers do not support."""

from __future__ import annotations

import tomllib
from datetime import UTC, datetime
from pathlib import Path

from relic.config import Config, EvalConfig, ProviderConfig, load_config
from relic.evaluator import EvalRecord, save_record
from relic.models import FileResult, MutationReport, Outcome, Usage
from relic.reporting import render_outcome_breakdown, render_scorecard
from relic.scorecard import (
    apply_thresholds,
    best_per_provider,
    explain,
    load_scores,
    score,
)

WHEN = datetime(2026, 9, 14, tzinfo=UTC)


def result(outcome: Outcome, *, before: int = 12, after: int = 7) -> FileResult:
    return FileResult(
        path=f"{outcome.value}.py",
        outcome=outcome,
        detail="",
        provider="p",
        model="m",
        lines_before=40,
        lines_after=34,
        complexity_before=before,
        complexity_after=after,
        tests_generated=5,
        safety_net_passed=outcome is not Outcome.SKIPPED_SAFETY_NET,
        mutation=MutationReport(total=10, killed=8),
        usage=Usage(prompt_tokens=100, completion_tokens=40),
    )


def record_of(provider: str, outcomes: list[Outcome]) -> EvalRecord:
    return EvalRecord(
        provider=provider,
        model=f"{provider}-model",
        run_at=WHEN.isoformat(),
        corpus="evals/corpus",
        corpus_files=len(outcomes),
        wall_time_s=4.0,
        results=[result(outcome) for outcome in outcomes],
    )


def test_success_rate_counts_only_files_that_cleared_every_gate() -> None:
    row = score(
        record_of(
            "p",
            [
                Outcome.REFACTORED,
                Outcome.REFACTORED,
                Outcome.SKIPPED_VERIFICATION,
                Outcome.ERROR,
            ],
        )
    )
    assert row.attempted == 4
    assert row.refactored == 2
    assert row.success_rate == 0.5


def test_the_safety_net_rate_is_separate_from_the_success_rate() -> None:
    outcomes = [
        Outcome.REFACTORED,
        Outcome.SKIPPED_SAFETY_NET,
        Outcome.SKIPPED_NO_IMPROVEMENT,
    ]
    row = score(record_of("p", outcomes))
    assert row.success_rate < row.safety_net_rate
    assert row.safety_net_rate == 2 / 3


def test_complexity_is_totalled_over_applied_files_only() -> None:
    row = score(record_of("p", [Outcome.REFACTORED, Outcome.SKIPPED_VERIFICATION]))
    assert row.complexity_before == 12
    assert row.complexity_after == 7
    assert row.complexity_delta == -5


def test_mutation_scores_are_averaged() -> None:
    row = score(record_of("p", [Outcome.REFACTORED, Outcome.REFACTORED]))
    assert row.mean_mutation_score == 0.8


def test_a_provider_with_no_results_scores_zero_rather_than_dividing_by_zero() -> None:
    row = score(EvalRecord(provider="p", model="m", run_at="", corpus="", corpus_files=0))
    assert row.success_rate == 0.0
    assert row.safety_net_rate == 0.0
    assert row.mean_mutation_score == 0.0


def test_scores_load_best_first(tmp_path: Path) -> None:
    results = tmp_path / "results"
    save_record(record_of("weak", [Outcome.ERROR] * 4), results)
    save_record(record_of("strong", [Outcome.REFACTORED] * 4), results)
    assert [row.provider for row in load_scores(results)] == ["strong", "weak"]


def test_a_provider_below_the_bar_is_disabled_and_the_reason_is_written_down(
    tmp_path: Path,
) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=4),
        providers={
            "weak": ProviderConfig(name="weak", model="weak-model"),
            "strong": ProviderConfig(name="strong"),
        },
    )
    scores = [
        score(record_of("weak", [Outcome.REFACTORED, *[Outcome.SKIPPED_VERIFICATION] * 3])),
        score(record_of("strong", [Outcome.REFACTORED] * 4)),
    ]

    decisions = apply_thresholds(config, scores, now=WHEN)

    assert [d.provider for d in decisions] == ["weak"]
    assert config.providers["weak"].enabled is False
    assert config.providers["strong"].enabled is True

    written = tomllib.loads(config.path.read_text())
    entry = written["providers"]["weak"]
    assert entry["enabled"] is False
    assert entry["model"] == "weak-model", "the model id survives being disabled"
    recorded = entry["decisions"][0]
    assert recorded["date"] == "2026-09-14"
    assert recorded["metric"] == "success_rate"
    assert recorded["value"] == 0.25
    assert recorded["threshold"] == 0.6
    assert recorded["samples"] == 4
    assert "below the 60% threshold" in recorded["reason"]


def test_a_provider_is_not_judged_on_too_few_samples(tmp_path: Path) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=4),
        providers={"weak": ProviderConfig(name="weak")},
    )
    decisions = apply_thresholds(config, [score(record_of("weak", [Outcome.ERROR] * 3))], now=WHEN)
    assert decisions == []
    assert config.providers["weak"].enabled is True
    assert not config.path.exists(), "nothing changed, so nothing was written"


def test_an_already_disabled_provider_is_not_disabled_again(tmp_path: Path) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=2),
        providers={"weak": ProviderConfig(name="weak", enabled=False)},
    )
    assert apply_thresholds(config, [score(record_of("weak", [Outcome.ERROR] * 4))], now=WHEN) == []


def test_decisions_accumulate_rather_than_replace(tmp_path: Path) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=2),
        providers={
            "weak": ProviderConfig(
                name="weak", decisions=({"date": "2026-01-01", "action": "disabled"},)
            )
        },
    )
    apply_thresholds(config, [score(record_of("weak", [Outcome.ERROR] * 4))], now=WHEN)
    assert len(config.providers["weak"].decisions) == 2


def test_a_disabled_provider_survives_a_config_reload(tmp_path: Path) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=2),
        providers={"weak": ProviderConfig(name="weak")},
    )
    apply_thresholds(config, [score(record_of("weak", [Outcome.ERROR] * 4))], now=WHEN)

    reloaded = load_config(config.path)

    assert reloaded.providers["weak"].enabled is False
    assert reloaded.enabled_providers() == []
    assert len(reloaded.providers["weak"].decisions) == 1


def test_why_prints_the_evidence_and_how_to_undo_it(tmp_path: Path) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=2),
        providers={"weak": ProviderConfig(name="weak", model="weak-1")},
    )
    apply_thresholds(config, [score(record_of("weak", [Outcome.ERROR] * 4))], now=WHEN)

    text = explain(config, "weak")

    assert "weak is currently disabled" in text
    assert "2026-09-14" in text
    assert "success_rate=0.0" in text
    assert "threshold=0.6" in text
    assert "set enabled = true" in text


def test_why_on_a_provider_with_no_history_says_so(tmp_path: Path) -> None:
    config = Config(path=tmp_path / "relic.toml", providers={"groq": ProviderConfig(name="groq")})
    text = explain(config, "groq")
    assert "currently enabled" in text
    assert "No threshold decisions" in text


def test_the_table_renders_the_numbers_and_a_legend() -> None:
    rendered = render_scorecard([score(record_of("mock", [Outcome.REFACTORED] * 4))])
    assert "mock" in rendered
    assert "100%" in rendered
    assert "0 means an offline provider" in rendered


def test_an_empty_scorecard_says_what_to_run() -> None:
    assert "Run `relic eval` first" in render_scorecard([])
    assert render_outcome_breakdown([]) == ""


def test_a_provider_is_judged_on_its_best_model(tmp_path: Path) -> None:
    """One weak model must not retire an adapter whose other model is fine."""
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=2),
        providers={"groq": ProviderConfig(name="groq")},
    )
    weak = record_of("groq", [Outcome.ERROR] * 4)
    weak.model = "weak-model"
    strong = record_of("groq", [Outcome.REFACTORED] * 4)
    strong.model = "strong-model"

    decisions = apply_thresholds(config, [score(weak), score(strong)], now=WHEN)

    assert decisions == []
    assert config.providers["groq"].enabled is True


def test_best_per_provider_keeps_one_row_each() -> None:
    weak = record_of("groq", [Outcome.ERROR] * 4)
    weak.model = "weak"
    strong = record_of("groq", [Outcome.REFACTORED] * 4)
    strong.model = "strong"
    best = best_per_provider([score(weak), score(strong)])
    assert [row.model for row in best] == ["strong"]


def test_the_breakdown_shows_where_files_stopped() -> None:
    rendered = render_outcome_breakdown(
        [score(record_of("p", [Outcome.REFACTORED, Outcome.SKIPPED_VACUOUS_TESTS]))]
    )
    assert "vacuous" in rendered


def test_the_breakdown_names_the_model_so_rows_can_be_told_apart() -> None:
    """One provider can serve several models; a provider-only column hides which."""
    fast = record_of("groq", [Outcome.REFACTORED] * 4)
    fast.model = "qwen/qwen3.8-27b"
    slow = record_of("groq", [Outcome.ERROR] * 4)
    slow.model = "openai/gpt-oss-20b"

    rendered = render_outcome_breakdown([score(fast), score(slow)])

    assert "qwen/qwen3.8-27b" in rendered
    assert "openai/gpt-oss-20b" in rendered
    assert rendered.splitlines()[0].split() == [
        "provider",
        "model",
        "applied",
        "net",
        "failed",
        "vacuous",
        "behaviour",
        "no",
        "gain",
        "error",
    ]


def test_a_recovered_provider_is_switched_back_on(tmp_path: Path) -> None:
    """Disabling only would be a ratchet: a model that recovers stays off."""
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=2),
        providers={"groq": ProviderConfig(name="groq")},
    )
    apply_thresholds(config, [score(record_of("groq", [Outcome.ERROR] * 4))], now=WHEN)
    assert config.providers["groq"].enabled is False

    decisions = apply_thresholds(
        config, [score(record_of("groq", [Outcome.REFACTORED] * 4))], now=WHEN
    )

    recovered = config.providers["groq"]
    assert [d.action for d in decisions] == ["re-enabled"]
    assert recovered.enabled is True
    assert len(recovered.decisions) == 2
    assert "at or above the 60% threshold" in recovered.decisions[1]["reason"]


def test_a_provider_a_person_disabled_is_never_switched_back_on(tmp_path: Path) -> None:
    """Relic reverses its own decisions, not anyone else's."""
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=2),
        providers={"openai": ProviderConfig(name="openai", enabled=False)},
    )

    decisions = apply_thresholds(
        config, [score(record_of("openai", [Outcome.REFACTORED] * 4))], now=WHEN
    )

    assert decisions == []
    assert config.providers["openai"].enabled is False


def test_re_enabling_is_not_repeated_once_it_has_happened(tmp_path: Path) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=2),
        providers={"groq": ProviderConfig(name="groq")},
    )
    strong = [score(record_of("groq", [Outcome.REFACTORED] * 4))]
    apply_thresholds(config, [score(record_of("groq", [Outcome.ERROR] * 4))], now=WHEN)
    apply_thresholds(config, strong, now=WHEN)

    assert apply_thresholds(config, strong, now=WHEN) == []
    assert len(config.providers["groq"].decisions) == 2


def test_the_decision_history_reads_in_order(tmp_path: Path) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=2),
        providers={"groq": ProviderConfig(name="groq", model="openai/gpt-oss-120b")},
    )
    apply_thresholds(config, [score(record_of("groq", [Outcome.ERROR] * 4))], now=WHEN)
    apply_thresholds(config, [score(record_of("groq", [Outcome.REFACTORED] * 4))], now=WHEN)

    text = explain(config, "groq")

    assert "groq is currently enabled" in text
    assert text.index("disabled  success_rate") < text.index("re-enabled  success_rate")
    assert "set enabled = false" in text


def record_with_model(provider: str, model: str, outcomes: list[Outcome]) -> EvalRecord:
    return EvalRecord(
        provider=provider,
        model=model,
        run_at=WHEN.isoformat(),
        corpus="evals/corpus",
        corpus_files=len(outcomes),
        wall_time_s=4.0,
        results=[result(outcome) for outcome in outcomes],
    )


def test_a_short_smoke_run_cannot_rescue_a_provider_the_full_corpus_retired(
    tmp_path: Path,
) -> None:
    """The min_samples floor used to be applied to the winner, after the pick.

    So an unrelated two-file run at 100% won on rate, failed the floor, and
    took the ten-file run that failed the bar down with it. No decision, no
    message, and `--why` reporting nothing recorded.
    """
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=4),
        providers={"groq": ProviderConfig(name="groq", model="big")},
    )
    full_corpus = score(
        record_with_model("groq", "big", [Outcome.REFACTORED, *[Outcome.ERROR] * 9])
    )
    smoke = score(record_with_model("groq", "smoke", [Outcome.REFACTORED] * 2))

    decisions = apply_thresholds(config, [smoke, full_corpus], now=WHEN)

    assert [d.action for d in decisions] == ["disabled"]
    assert config.providers["groq"].enabled is False
    assert "big" in config.providers["groq"].decisions[0]["reason"]


def test_a_short_run_still_cannot_retire_anything_on_its_own(tmp_path: Path) -> None:
    """The guarantee in the other direction, which always held. Control."""
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=4),
        providers={"groq": ProviderConfig(name="groq")},
    )

    decisions = apply_thresholds(
        config, [score(record_with_model("groq", "m", [Outcome.ERROR] * 2))], now=WHEN
    )

    assert decisions == []
    assert config.providers["groq"].enabled is True


def test_the_best_measured_model_becomes_the_one_later_runs_use(tmp_path: Path) -> None:
    """Measuring that one model is better and then never using it is a report.

    This is the shipped state the harness produced: `groq` survived retirement
    on qwen's 75% while `relic.toml` pinned the 50% model, so every real run
    went through the worse one and the eval's own answer changed nothing.
    """
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=4),
        providers={"groq": ProviderConfig(name="groq", model="weaker")},
    )
    weaker = score(
        record_with_model("groq", "weaker", [Outcome.REFACTORED] * 4 + [Outcome.ERROR] * 4)
    )
    stronger = score(
        record_with_model("groq", "stronger", [Outcome.REFACTORED] * 6 + [Outcome.ERROR] * 2)
    )

    decisions = apply_thresholds(config, [stronger, weaker], now=WHEN)

    assert [d.action for d in decisions] == ["model-adopted"]
    assert config.providers["groq"].model == "stronger"
    assert config.providers["groq"].enabled is True
    reason = config.providers["groq"].decisions[0]["reason"]
    assert "stronger" in reason and "weaker" in reason
    assert "75%" in reason and "50%" in reason


def test_a_pinned_model_nothing_has_measured_is_left_alone(tmp_path: Path) -> None:
    """An unmeasured pin is not evidence of anything, so it is not overruled."""
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=4),
        providers={"groq": ProviderConfig(name="groq", model="never-evaluated")},
    )
    measured = score(
        record_with_model("groq", "measured", [Outcome.REFACTORED] * 6 + [Outcome.ERROR] * 2)
    )

    assert apply_thresholds(config, [measured], now=WHEN) == []
    assert config.providers["groq"].model == "never-evaluated"


def test_nothing_happens_when_the_configured_model_is_already_the_best(
    tmp_path: Path,
) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=4),
        providers={"groq": ProviderConfig(name="groq", model="best")},
    )
    rows = [
        score(record_with_model("groq", "best", [Outcome.REFACTORED] * 6 + [Outcome.ERROR] * 2)),
        score(record_with_model("groq", "worse", [Outcome.REFACTORED] * 5 + [Outcome.ERROR] * 3)),
    ]

    assert apply_thresholds(config, rows, now=WHEN) == []
    assert config.providers["groq"].model == "best"


def test_a_re_enable_adopts_the_model_that_cleared_the_bar(tmp_path: Path) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.6, min_samples=4),
        providers={"groq": ProviderConfig(name="groq", model="old")},
    )
    apply_thresholds(
        config, [score(record_with_model("groq", "old", [Outcome.ERROR] * 4))], now=WHEN
    )
    assert config.providers["groq"].enabled is False

    apply_thresholds(
        config, [score(record_with_model("groq", "new", [Outcome.REFACTORED] * 4))], now=WHEN
    )

    recovered = config.providers["groq"]
    assert recovered.enabled is True
    assert recovered.model == "new", "the model that earned the reversal is the one it gets"


def test_disabling_a_provider_leaves_a_pinned_model_alone(tmp_path: Path) -> None:
    """A disable is a decision about the provider, not about which model to use.

    Writing the judged model there hands the operator a model they never chose
    the moment they do what the docstring tells them and set `enabled = true`
    again, with nothing in the reason saying so.
    """
    config = Config(
        path=tmp_path / "relic.toml",
        eval=EvalConfig(min_success_rate=0.7, min_samples=4),
        providers={"openai": ProviderConfig(name="openai", model="gpt-4")},
    )
    rows = [
        score(
            record_with_model(
                "openai", "gpt-3.5-turbo", [Outcome.REFACTORED] * 4 + [Outcome.ERROR] * 6
            )
        ),
        score(record_with_model("openai", "gpt-4", [Outcome.REFACTORED] * 3 + [Outcome.ERROR] * 7)),
    ]

    decisions = apply_thresholds(config, rows, now=WHEN)

    assert [d.action for d in decisions] == ["disabled"]
    assert config.providers["openai"].enabled is False
    assert config.providers["openai"].model == "gpt-4", "the pin is the operator's"
