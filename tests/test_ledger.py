"""The run ledger: the record that makes an unattended run answerable."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from relic.ledger import LEDGER_VERSION, RunLedger, ledger_path, list_runs, new_run_id
from relic.models import FileResult, MutationReport, Outcome, Usage


def make_result(path: str, outcome: Outcome = Outcome.REFACTORED) -> FileResult:
    return FileResult(
        path=path,
        outcome=outcome,
        detail="complexity 9 -> 5",
        provider="mock",
        model="deterministic-rewrites",
        lines_before=40,
        lines_after=32,
        complexity_before=9,
        complexity_after=5,
        tests_generated=6,
        safety_net_passed=True,
        mutation=MutationReport(total=8, killed=7, survivors=("constant: 0 -> 1",)),
        verification_passed=True,
        branch="relic/legacy-20260914-120000",
        usage=Usage(prompt_tokens=100, completion_tokens=50),
        wall_time_s=12.5,
        evidence={"note": "kept"},
    )


def test_run_ids_sort_by_time(tmp_path: Path) -> None:
    earlier = new_run_id(datetime(2026, 9, 14, 8, 0, 0, tzinfo=UTC))
    later = new_run_id(datetime(2026, 9, 14, 9, 0, 0, tzinfo=UTC))
    assert earlier < later
    assert earlier.startswith("20260914-080000-")


def test_every_recorded_verdict_is_persisted_immediately(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")

    ledger.record(make_result("a.py"))

    assert ledger.path.is_file()
    written = json.loads(ledger.path.read_text())
    assert written["version"] == LEDGER_VERSION
    assert len(written["results"]) == 1
    assert written["finished_at"] is None


def test_a_ledger_round_trips_with_its_evidence_intact(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")
    ledger.record(make_result("a.py"))
    ledger.record(make_result("b.py", Outcome.SKIPPED_VACUOUS_TESTS))
    ledger.finish()

    reloaded = RunLedger.load(ledger.path)

    assert reloaded.run_id == ledger.run_id
    assert len(reloaded.results) == 2
    assert reloaded.finished_at is not None
    first = reloaded.results[0]
    assert first.mutation is not None
    assert first.mutation.killed == 7
    assert first.mutation.survivors == ("constant: 0 -> 1",)
    assert first.usage.total_tokens == 150
    assert first.evidence == {"note": "kept"}
    assert first.branch == "relic/legacy-20260914-120000"


def test_outcomes_are_counted_with_every_key_present(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")
    ledger.record(make_result("a.py"))
    ledger.record(make_result("b.py", Outcome.SKIPPED_SAFETY_NET))
    ledger.record(make_result("c.py", Outcome.SKIPPED_SAFETY_NET))

    counts = ledger.counts()

    assert counts["refactored"] == 1
    assert counts["skipped_safety_net"] == 2
    assert counts["error"] == 0, "absent outcomes still report zero"
    assert set(counts) == {outcome.value for outcome in Outcome}


def test_token_spend_is_totalled_across_the_run(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "groq", "gpt-oss-120b", ledger_dir=tmp_path / "runs")
    ledger.record(make_result("a.py"))
    ledger.record(make_result("b.py"))
    assert ledger.total_usage.total_tokens == 300


def test_completed_paths_are_what_a_resume_skips(tmp_path: Path) -> None:
    """An error is not a verdict a resume should honour.

    The file was never decided: a commit hook rejected it, a connection
    dropped. Skipping it on resume makes a transient failure permanent and
    then reports the run as a full success.
    """
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")
    ledger.record(make_result("a.py"))
    ledger.record(make_result("b.py", Outcome.ERROR))
    assert ledger.completed_paths == {"a.py"}


def test_a_retried_file_replaces_its_earlier_verdict(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")
    ledger.record(make_result("a.py", Outcome.ERROR))
    ledger.record(make_result("a.py", Outcome.REFACTORED))

    assert [(r.path, r.outcome) for r in ledger.results] == [("a.py", Outcome.REFACTORED)]


def test_the_budget_belongs_to_the_run_and_ignores_files_it_will_retry(
    tmp_path: Path,
) -> None:
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs", max_files=2)
    assert ledger.remaining_budget == 2

    ledger.record(make_result("a.py"))
    assert ledger.remaining_budget == 1

    ledger.record(make_result("b.py", Outcome.ERROR))
    assert ledger.remaining_budget == 1, "an error is a retry, not a file spent"

    ledger.record(make_result("c.py"))
    assert ledger.remaining_budget == 0
    assert ledger.budget_spent is True


def test_no_cap_is_not_the_same_as_a_spent_cap(tmp_path: Path) -> None:
    """Zero used to mean both, so a spent budget read as unbounded."""
    unbounded = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")
    assert unbounded.remaining_budget is None
    assert unbounded.budget_spent is False


def test_refactored_lists_only_the_successes(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")
    ledger.record(make_result("a.py"))
    ledger.record(make_result("b.py", Outcome.SKIPPED_NO_IMPROVEMENT))
    assert [r.path for r in ledger.refactored] == ["a.py"]


def test_the_ledger_is_written_atomically(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")
    ledger.record(make_result("a.py"))
    assert list((tmp_path / "runs").glob("*.tmp")) == []


def test_runs_are_listed_newest_first(tmp_path: Path) -> None:
    runs = tmp_path / "runs"
    for run_id in ("20260914-080000-aaa", "20260914-090000-bbb"):
        RunLedger.create(tmp_path, "mock", "m1", ledger_dir=runs, run_id=run_id).save()
    listed = [p.stem for p in list_runs(tmp_path, runs)]
    assert listed == ["20260914-090000-bbb", "20260914-080000-aaa"]


def test_listing_runs_where_there_are_none_is_empty(tmp_path: Path) -> None:
    assert list_runs(tmp_path, tmp_path / "absent") == []


def test_the_ledger_path_is_derived_from_the_run_id(tmp_path: Path) -> None:
    path = ledger_path(tmp_path, "20260914-080000-aaa", tmp_path / "runs")
    assert path.name == "20260914-080000-aaa.json"


def test_loading_a_missing_ledger_raises(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        RunLedger.load(tmp_path / "nope.json")


def test_a_file_that_keeps_erroring_stops_taking_the_last_budget_slot(
    tmp_path: Path,
) -> None:
    """Retrying an error is right. Retrying it forever starves everything else.

    An error costs a queue slot whether or not it produced anything, so a file
    that fails the same way every time would re-take the last slot on every
    resume and nothing ranked behind it would ever be attempted.
    """
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs", max_files=2)

    ledger.record(make_result("a.py", Outcome.ERROR))
    assert ledger.completed_paths == set(), "the first error is a retry"
    assert ledger.remaining_budget == 2

    ledger.record(make_result("a.py", Outcome.ERROR))
    assert ledger.results[0].attempts == 2
    assert ledger.completed_paths == {"a.py"}, "the second is a verdict"
    assert ledger.remaining_budget == 1


def test_the_attempt_count_survives_a_round_trip(tmp_path: Path) -> None:
    ledger = RunLedger.create(tmp_path, "mock", "m1", ledger_dir=tmp_path / "runs")
    ledger.record(make_result("a.py", Outcome.ERROR))
    ledger.record(make_result("a.py", Outcome.ERROR))

    assert RunLedger.load(ledger.path).results[0].attempts == 2
