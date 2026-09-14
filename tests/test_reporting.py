"""Rendering. Formatting is kept apart from measurement, so it is tested apart."""

from __future__ import annotations

from pathlib import Path

from relic.ledger import RunLedger
from relic.models import Candidate, FileResult, MutationReport, Outcome, Usage
from relic.reporting import render_candidates, render_file_result, render_run


def candidate(name: str, score: float, *, tested: bool = False) -> Candidate:
    return Candidate(
        path=Path(f"/repo/{name}"),
        lines=120,
        complexity=18,
        functions=4,
        classes=1,
        has_tests=tested,
        score=score,
        reasons=("complexity 18", "120 lines"),
    )


def result(outcome: Outcome, **fields: object) -> FileResult:
    defaults: dict[str, object] = {
        "path": "/repo/billing.py",
        "outcome": outcome,
        "detail": "a stated reason",
        "provider": "mock",
        "model": "deterministic-rewrites",
    }
    defaults.update(fields)
    return FileResult(**defaults)  # type: ignore[arg-type]


def test_candidates_render_as_an_aligned_table() -> None:
    rendered = render_candidates([candidate("a.py", 300.0), candidate("b.py", 12.5, tested=True)])
    lines = rendered.splitlines()
    assert lines[0].startswith("file")
    assert "300.0" in rendered
    assert "yes" in rendered and "no" in rendered


def test_an_empty_ranking_explains_itself() -> None:
    assert "No candidates" in render_candidates([])


def test_a_successful_file_shows_the_complexity_move_and_branch() -> None:
    rendered = render_file_result(
        result(
            Outcome.REFACTORED,
            complexity_before=18,
            complexity_after=11,
            branch="relic/billing-20260914-120000",
        )
    )
    assert "billing.py: applied" in rendered
    assert "18 -> 11" in rendered
    assert "relic/billing-20260914-120000" in rendered


def test_a_skipped_file_shows_why() -> None:
    rendered = render_file_result(result(Outcome.SKIPPED_VACUOUS_TESTS))
    assert "tests caught nothing" in rendered
    assert "a stated reason" in rendered


def test_every_outcome_has_a_label() -> None:
    for outcome in Outcome:
        assert render_file_result(result(outcome)).strip()


def test_a_run_summary_counts_only_what_happened(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")
    ledger.considered = 9
    ledger.record(
        result(
            Outcome.REFACTORED,
            path="/repo/a.py",
            branch="relic/a-1",
            mutation=MutationReport(total=8, killed=7),
        )
    )
    ledger.record(result(Outcome.SKIPPED_SAFETY_NET, path="/repo/b.py"))

    rendered = render_run(ledger)

    assert "considered 9 files, acted on 2" in rendered
    assert "1  applied" in rendered
    assert "1  skipped, tests failed on the original" in rendered
    assert "tests caught nothing" not in rendered, "zero counts are not printed"
    assert "relic/a-1" in rendered
    assert "tokens: 0 (offline provider)" in rendered
    assert str(ledger.path) in rendered


def test_a_paid_run_reports_its_token_total(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "groq", "gpt-oss-120b", ledger_dir=tmp_path / "runs")
    ledger.record(result(Outcome.REFACTORED, usage=Usage(prompt_tokens=900, completion_tokens=250)))
    assert "tokens: 1150" in render_run(ledger)
