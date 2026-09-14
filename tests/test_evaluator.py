"""Measuring a provider over a fixed corpus."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from relic.config import Config, EvalConfig, GuardConfig, ProviderConfig
from relic.evaluator import (
    EvalError,
    EvalRecord,
    corpus_files,
    load_record,
    load_records,
    model_slug,
    run_eval,
    save_record,
)
from relic.models import Outcome
from relic.providers import build

REFACTORABLE = (
    "def total(items):\n"
    "    result = 0\n"
    "    for item in items:\n"
    "        result = result + item\n"
    "    return result\n"
)


@pytest.fixture
def corpus(tmp_path: Path) -> Path:
    directory = tmp_path / "corpus"
    directory.mkdir()
    for name in ("alpha", "beta", "gamma"):
        (directory / f"{name}.py").write_text(REFACTORABLE, encoding="utf-8")
    (directory / "_private.py").write_text(REFACTORABLE, encoding="utf-8")
    return directory


def make_config(tmp_path: Path) -> Config:
    return Config(
        path=tmp_path / "relic.toml",
        guards=GuardConfig(min_mutation_score=0.4, max_mutants=4),
        eval=EvalConfig(corpus_dir=str(tmp_path / "corpus")),
    )


def test_the_corpus_is_enumerated_in_a_fixed_order(corpus: Path) -> None:
    names = [p.name for p in corpus_files(corpus)]
    assert names == ["alpha.py", "beta.py", "gamma.py"]
    assert "_private.py" not in names


def test_a_missing_corpus_is_reported(tmp_path: Path) -> None:
    with pytest.raises(EvalError, match="No corpus at"):
        corpus_files(tmp_path / "nope")


def test_an_empty_corpus_is_reported(tmp_path: Path) -> None:
    empty = tmp_path / "corpus"
    empty.mkdir()
    with pytest.raises(EvalError, match="is empty"):
        run_eval(build("mock", ProviderConfig(name="mock")), make_config(tmp_path))


def test_an_eval_scores_every_corpus_file(corpus: Path, tmp_path: Path) -> None:
    record = run_eval(build("mock", ProviderConfig(name="mock")), make_config(tmp_path))

    assert record.provider == "mock"
    assert record.model == "deterministic-rewrites"
    assert record.corpus_files == 3
    assert len(record.results) == 3
    assert all(r.outcome is Outcome.REFACTORED for r in record.results)
    assert record.wall_time_s > 0


def test_an_eval_never_modifies_the_corpus(corpus: Path, tmp_path: Path) -> None:
    before = {p.name: p.read_text() for p in corpus.glob("*.py")}

    run_eval(build("mock", ProviderConfig(name="mock")), make_config(tmp_path))

    assert {p.name: p.read_text() for p in corpus.glob("*.py")} == before
    assert list(corpus.glob("test_*.py")) == []


def test_the_limit_caps_the_corpus(corpus: Path, tmp_path: Path) -> None:
    record = run_eval(build("mock", ProviderConfig(name="mock")), make_config(tmp_path), limit=2)
    assert len(record.results) == 2


def test_a_weak_provider_is_recorded_as_failing_rather_than_crashing(
    corpus: Path, tmp_path: Path
) -> None:
    (corpus / "alpha.py").write_text(
        "def total(items):\n"
        "    result = 100\n"
        "    for item in items:\n"
        "        result += item\n"
        "    return result\n",
        encoding="utf-8",
    )
    record = run_eval(build("mock-naive", ProviderConfig(name="mock-naive")), make_config(tmp_path))

    outcomes = [r.outcome for r in record.results]
    assert Outcome.SKIPPED_VERIFICATION in outcomes


def test_a_record_round_trips_through_disk(corpus: Path, tmp_path: Path) -> None:
    record = run_eval(build("mock", ProviderConfig(name="mock")), make_config(tmp_path))
    results_dir = tmp_path / "results"

    path = save_record(record, results_dir)
    reloaded = load_record(path)

    assert path.name == "mock__deterministic-rewrites.json"
    assert reloaded.provider == record.provider
    assert len(reloaded.results) == len(record.results)
    assert reloaded.results[0].mutation is not None


def test_saving_replaces_that_provider_and_models_previous_record(
    corpus: Path, tmp_path: Path
) -> None:
    results_dir = tmp_path / "results"
    record = run_eval(build("mock", ProviderConfig(name="mock")), make_config(tmp_path), limit=1)
    save_record(record, results_dir)
    save_record(record, results_dir)
    assert len(list(results_dir.glob("*.json"))) == 1


def test_two_models_from_one_provider_are_recorded_separately(tmp_path: Path) -> None:
    results_dir = tmp_path / "results"
    for model in ("openai/gpt-oss-120b", "openai/gpt-oss-20b"):
        save_record(
            EvalRecord(provider="groq", model=model, run_at="now", corpus="c", corpus_files=0),
            results_dir,
        )
    names = sorted(p.name for p in results_dir.glob("*.json"))
    assert names == ["groq__openai-gpt-oss-120b.json", "groq__openai-gpt-oss-20b.json"]
    assert [r.model for r in load_records(results_dir)] == [
        "openai/gpt-oss-120b",
        "openai/gpt-oss-20b",
    ]


def test_records_are_loaded_sorted_by_provider(tmp_path: Path) -> None:
    results_dir = tmp_path / "results"
    for name in ("zeta", "alpha"):
        save_record(
            EvalRecord(provider=name, model="m", run_at="now", corpus="c", corpus_files=0),
            results_dir,
        )
    assert [r.provider for r in load_records(results_dir)] == ["alpha", "zeta"]


def test_a_model_id_with_a_slash_becomes_a_safe_filename() -> None:
    assert model_slug("openai/gpt-oss-120b") == "openai-gpt-oss-120b"
    assert model_slug("") == "default"


def test_loading_from_a_missing_directory_is_empty(tmp_path: Path) -> None:
    assert load_records(tmp_path / "absent") == []


def test_an_unreadable_record_is_skipped_rather_than_fatal(tmp_path: Path) -> None:
    results_dir = tmp_path / "results"
    results_dir.mkdir()
    (results_dir / "broken.json").write_text("{not json", encoding="utf-8")
    save_record(
        EvalRecord(provider="good", model="m", run_at="now", corpus="c", corpus_files=0),
        results_dir,
    )
    assert [r.provider for r in load_records(results_dir)] == ["good"]


def test_a_record_carries_its_token_total(tmp_path: Path) -> None:
    results_dir = tmp_path / "results"
    record = EvalRecord(provider="p", model="m", run_at="now", corpus="c", corpus_files=0)
    path = save_record(record, results_dir)
    assert json.loads(path.read_text())["usage"]["total_tokens"] == 0


def test_a_record_whose_results_are_not_objects_is_skipped_not_fatal(
    tmp_path: Path,
) -> None:
    """A string iterates into characters, and a character has no `.get`.

    `evals/results/` is committed and append-only across versions, so one
    unreadable file must degrade to a missing row rather than take out `relic
    eval`, `relic scorecard` and `--why` together.
    """
    results = tmp_path / "results"
    results.mkdir()
    (results / "broken.json").write_text(
        json.dumps({"provider": "x", "model": "m", "results": "oops"}), encoding="utf-8"
    )
    good = EvalRecord(
        provider="mock", model="m", run_at="now", corpus="c", corpus_files=0, results=[]
    )
    save_record(good, results)

    loaded = load_records(results)

    assert [r.provider for r in loaded] == ["mock"], "control: the good record still loads"
