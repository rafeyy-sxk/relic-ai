"""The command line, exercised through typer's runner."""

from __future__ import annotations

import tomllib
from pathlib import Path

import pytest
from typer.testing import CliRunner

from relic.cli import _entry, app
from relic.config import Config, ProviderConfig

runner = CliRunner()

REFACTORABLE = (
    "def total(items):\n"
    "    result = 0\n"
    "    for item in items:\n"
    "        result = result + item\n"
    "    return result\n"
    "\n"
    "\n"
    "def biggest(numbers):\n"
    "    if not numbers:\n"
    "        return None\n"
    "    top = numbers[0]\n"
    "    for n in numbers:\n"
    "        if n > top:\n"
    "            top = n\n"
    "    return top\n"
)

CONFIG = """
[scanner]
min_complexity = 1

[guards]
min_mutation_score = 0.4
max_mutants = 4

[eval]
corpus_dir = "corpus"
results_dir = "results"
min_success_rate = 0.6
min_samples = 2

[providers.mock]
enabled = true
"""


@pytest.fixture
def workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (tmp_path / "relic.toml").write_text(CONFIG, encoding="utf-8")
    (tmp_path / "legacy.py").write_text(REFACTORABLE, encoding="utf-8")
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    for name in ("alpha", "beta"):
        (corpus / f"{name}.py").write_text(REFACTORABLE, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_version_prints_the_version() -> None:
    result = runner.invoke(app, ["version"])
    assert result.exit_code == 0
    assert "relic" in result.stdout


def test_no_arguments_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "Refactor legacy Python" in result.stdout


def test_providers_lists_every_registered_adapter(workspace: Path) -> None:
    result = runner.invoke(app, ["providers"])
    assert result.exit_code == 0
    for name in ("groq", "anthropic", "openai", "ollama", "mock"):
        assert name in result.stdout
    assert "no key" in result.stdout, "hosted providers report they are unconfigured"
    assert "a run with no --provider uses: mock" in result.stdout


def test_the_providers_table_lines_up_under_its_own_header(workspace: Path) -> None:
    """It was a hand-written header literal over indented rows, and it shipped."""
    lines = runner.invoke(app, ["providers"]).stdout.splitlines()
    header, separator = lines[0], lines[1]

    assert set(separator) <= {"-", " "}
    assert len(separator) == len(header.rstrip())
    for row in lines[2:]:
        if not row.strip():
            break
        assert row.split()[0] == row.split()[0].strip(), "rows are not indented past the header"
        assert len(row.rstrip()) <= len(separator)


def test_a_disabled_provider_is_not_what_a_plain_run_picks(workspace: Path) -> None:
    """The headline feature. Retirement has to change what a real run does.

    `relic.toml` here enables `mock` and nothing else, so a no-flag run uses
    it. Switch it off and the same command refuses rather than quietly using
    the provider the scorecard just retired.
    """
    assert "using provider mock" in runner.invoke(app, ["refactor", "legacy.py"]).stdout

    config = workspace / "relic.toml"
    config.write_text(
        config.read_text().replace(
            "[providers.mock]\nenabled = true", "[providers.mock]\nenabled = false"
        ),
        encoding="utf-8",
    )

    retired = runner.invoke(app, ["refactor", "legacy.py"])
    assert retired.exit_code == 1
    assert "No enabled provider is configured" in retired.output

    named = runner.invoke(app, ["refactor", "legacy.py", "--provider", "mock", "--dry-run"])
    assert named.exit_code == 0, "disabled means not picked by default, not unavailable"
    assert "using provider" not in named.stdout


def test_scan_prints_the_reasons_when_asked(workspace: Path) -> None:
    """Two documents said the command prints them. Nothing printed them."""
    plain = runner.invoke(app, ["scan", "."])
    explained = runner.invoke(app, ["scan", ".", "--why"])

    assert explained.exit_code == 0
    assert "no tests found" in explained.stdout
    assert "worst block" in explained.stdout
    assert "no tests found" not in plain.stdout


def test_scan_at_debug_level_says_what_it_rejected(workspace: Path) -> None:
    """Rejection reasons went to a logger with no handler, at any level."""
    (workspace / "constants.py").write_text("x = 1\n", encoding="utf-8")

    result = runner.invoke(app, ["scan", ".", "--log-level", "DEBUG"])
    everything = result.output + (result.stderr or "")

    assert result.exit_code == 0
    assert "skipped candidate" in everything
    assert "defines no functions or classes" in everything
    assert "constants.py" in everything


def test_scan_ranks_the_files(workspace: Path) -> None:
    result = runner.invoke(app, ["scan", "."])
    assert result.exit_code == 0
    assert "legacy.py" in result.stdout
    assert "complexity" in result.stdout


def test_scan_on_an_empty_tree_says_so(tmp_path: Path) -> None:
    result = runner.invoke(app, ["scan", str(tmp_path)])
    assert result.exit_code == 0
    assert "No candidates" in result.stdout


def test_refactor_applies_a_file(workspace: Path) -> None:
    result = runner.invoke(app, ["refactor", "legacy.py", "--provider", "mock"])
    assert result.exit_code == 0
    assert "applied" in result.stdout
    assert "mutants killed" in result.stdout
    assert "sum(items)" in (workspace / "legacy.py").read_text()


def test_refactor_dry_run_changes_nothing(workspace: Path) -> None:
    before = (workspace / "legacy.py").read_text()
    result = runner.invoke(app, ["refactor", "legacy.py", "--provider", "mock", "--dry-run"])
    assert result.exit_code == 0
    assert (workspace / "legacy.py").read_text() == before


def test_refactor_on_a_missing_file_exits_nonzero(workspace: Path) -> None:
    result = runner.invoke(app, ["refactor", "absent.py"])
    assert result.exit_code == 1
    assert "is not a file" in result.stderr


def test_an_unknown_provider_names_the_known_ones(workspace: Path) -> None:
    result = runner.invoke(app, ["refactor", "legacy.py", "--provider", "nope"])
    assert result.exit_code == 1
    assert "Unknown provider 'nope'" in result.stderr
    assert "mock" in result.stderr


def test_watch_runs_unattended_and_writes_a_ledger(workspace: Path) -> None:
    result = runner.invoke(app, ["watch", ".", "--provider", "mock", "--max-files", "1"])
    assert result.exit_code == 0
    assert "considered" in result.stdout
    assert "ledger:" in result.stdout
    assert list((workspace / ".relic/runs").glob("*.json"))


def test_watch_dry_run_writes_no_source_changes(workspace: Path) -> None:
    before = (workspace / "legacy.py").read_text()
    result = runner.invoke(app, ["watch", ".", "--provider", "mock", "--dry-run"])
    assert result.exit_code == 0
    assert (workspace / "legacy.py").read_text() == before


def test_eval_scores_the_corpus_and_prints_the_table(workspace: Path) -> None:
    result = runner.invoke(app, ["eval", "--provider", "mock"])
    assert result.exit_code == 0
    assert "2 files scored" in result.stdout
    assert "success" in result.stdout
    assert (workspace / "results" / "mock__deterministic-rewrites.json").is_file()


def test_eval_with_a_weak_provider_disables_it_and_says_why(workspace: Path) -> None:
    """The auto-disable path, driven by a provider that genuinely fails."""
    failing = (
        "def total(items):\n"
        "    result = 100\n"
        "    for item in items:\n"
        "        result += item\n"
        "    return result\n"
    )
    for name in ("alpha", "beta"):
        (workspace / "corpus" / f"{name}.py").write_text(failing, encoding="utf-8")
    (workspace / "relic.toml").write_text(
        CONFIG + '\n[providers."mock-naive"]\nenabled = true\n', encoding="utf-8"
    )

    result = runner.invoke(app, ["eval", "--provider", "mock-naive"])

    assert result.exit_code == 0
    assert "disabled in relic.toml" in result.stdout
    written = tomllib.loads((workspace / "relic.toml").read_text())
    assert written["providers"]["mock-naive"]["enabled"] is False
    assert written["providers"]["mock-naive"]["decisions"][0]["metric"] == "success_rate"


def test_scorecard_reads_back_what_eval_wrote(workspace: Path) -> None:
    runner.invoke(app, ["eval", "--provider", "mock"])
    result = runner.invoke(app, ["scorecard", "--breakdown"])
    assert result.exit_code == 0
    assert "mock" in result.stdout
    assert "applied" in result.stdout


def test_scorecard_with_no_records_exits_nonzero(workspace: Path) -> None:
    result = runner.invoke(app, ["scorecard"])
    assert result.exit_code == 1
    assert "Run `relic eval` first" in result.stdout


def test_scorecard_why_explains_a_providers_state(workspace: Path) -> None:
    result = runner.invoke(app, ["scorecard", "--why", "mock"])
    assert result.exit_code == 0
    assert "mock is currently enabled" in result.stdout


def test_eval_with_no_enabled_providers_says_what_to_do(workspace: Path) -> None:
    (workspace / "relic.toml").write_text("[eval]\ncorpus_dir = 'corpus'\n", encoding="utf-8")
    result = runner.invoke(app, ["eval"])
    assert result.exit_code == 1
    assert "No providers are enabled" in result.stderr


def test_the_model_can_be_overridden_on_the_command_line(workspace: Path) -> None:
    result = runner.invoke(
        app, ["refactor", "legacy.py", "--provider", "mock", "--model", "custom", "--dry-run"]
    )
    assert result.exit_code == 0


def test_eval_with_only_unconfigured_providers_points_at_the_offline_one(
    workspace: Path,
) -> None:
    """A clone with no keys should be told what does work, not just fail."""
    (workspace / "relic.toml").write_text(
        CONFIG.replace("[providers.mock]", "[providers.groq]"), encoding="utf-8"
    )
    result = runner.invoke(app, ["eval"])
    assert result.exit_code == 1
    assert "skipped, not configured" in result.stdout
    assert "relic eval --provider mock" in result.stderr


def test_eval_re_measures_a_provider_relic_retired(workspace: Path) -> None:
    """Otherwise the re-enable it advertises can never fire on its own.

    A disabled provider was excluded from every default eval, so its stored
    record could not improve, so the one line `--why` prints about reversing
    itself needed a human to type the provider's name.
    """
    config = workspace / "relic.toml"
    config.write_text(
        config.read_text().replace(
            "[providers.mock]\nenabled = true",
            "[providers.mock]\nenabled = false\n"
            "[[providers.mock.decisions]]\n"
            'date = "2026-09-01"\naction = "disabled"\nmetric = "success_rate"\n'
            'value = 0.0\nthreshold = 0.6\nsamples = 2\nreason = "an earlier run"\n',
        ),
        encoding="utf-8",
    )

    result = runner.invoke(app, ["eval"])

    assert "retired, re-measuring" in result.stdout
    assert "mock" in result.stdout


def test_eval_does_not_re_measure_a_provider_a_person_disabled(workspace: Path) -> None:
    """Relic reverses its own decisions, not anyone else's. Control for the above."""
    config = workspace / "relic.toml"
    config.write_text(
        config.read_text().replace(
            "[providers.mock]\nenabled = true", "[providers.mock]\nenabled = false"
        ),
        encoding="utf-8",
    )

    result = runner.invoke(app, ["eval"])

    assert result.exit_code == 1
    assert "No providers are enabled" in result.output


def test_a_model_override_is_scoped_to_the_run_that_asked_for_it() -> None:
    """`relic eval` saves the config whenever a decision fires.

    The override used to be written into `config.providers` before that, so a
    one-off `-m some-model` became the committed default for the provider as a
    side effect of an unrelated disable. Adopting a model BECAUSE it measured
    better is a different thing, and is tested in test_scorecard.py.
    """
    config = Config(
        path=Path("relic.toml"),
        providers={"groq": ProviderConfig(name="groq", model="the-pinned-one")},
    )

    for_this_run = _entry(config, "groq", "a-one-off")

    assert for_this_run.model == "a-one-off"
    assert config.provider("groq").model == "the-pinned-one", "the file keeps its own answer"
    assert _entry(config, "groq", "").model == "the-pinned-one"


def test_a_first_run_with_no_config_at_all_uses_the_offline_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A `[providers]` table is a set of decisions. An absent one is not a no.

    Resolving the default from the config is what makes retirement real, and it
    broke the zero-config first run on the way: an empty provider list is not
    "every provider is retired", it is "nobody has said anything yet".
    """
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sample.py").write_text(REFACTORABLE, encoding="utf-8")
    assert not (tmp_path / "relic.toml").exists()

    result = runner.invoke(app, ["refactor", "sample.py", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert "using provider mock" in result.stdout
    assert "the built-in defaults" in result.stdout, "it must not name a file that is absent"
