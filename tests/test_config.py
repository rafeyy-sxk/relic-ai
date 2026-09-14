"""Configuration: committed settings, and secrets that stay out of them."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

import pytest

from relic.config import Config, ProviderConfig, find_upwards, load_config, load_dotenv
from relic.models import DEFAULT_MIN_MUTATION_SCORE


def test_an_absent_config_is_all_defaults(tmp_path: Path) -> None:
    config = load_config(root=tmp_path)
    assert config.run.max_files == 5
    assert config.guards.min_mutation_score == 0.7
    assert config.eval.min_success_rate == 0.6
    assert config.providers == {}
    assert "tests" in config.scanner.exclude


def test_every_section_is_read(tmp_path: Path) -> None:
    (tmp_path / "relic.toml").write_text(
        """
        [run]
        max_files = 9
        branch_prefix = "bot"
        test_timeout_seconds = 30

        [scanner]
        max_file_lines = 120
        min_complexity = 3
        exclude = ["vendor"]

        [guards]
        min_mutation_score = 0.85
        max_mutants = 20
        require_complexity_drop = false

        [eval]
        corpus_dir = "cases"
        results_dir = "out"
        min_success_rate = 0.75
        min_samples = 8

        [providers.groq]
        enabled = true
        model = "openai/gpt-oss-20b"
        base_url = "https://example.test/v1"
        """,
        encoding="utf-8",
    )
    config = load_config(root=tmp_path)

    assert config.run.max_files == 9
    assert config.run.branch_prefix == "bot"
    assert config.scanner.exclude == ("vendor",)
    assert config.guards.min_mutation_score == 0.85
    assert config.guards.require_complexity_drop is False
    assert config.eval.corpus_dir == "cases"
    assert config.provider("groq").model == "openai/gpt-oss-20b"
    assert config.provider("groq").base_url == "https://example.test/v1"


def test_a_partial_config_keeps_the_defaults_around_it(tmp_path: Path) -> None:
    (tmp_path / "relic.toml").write_text("[run]\nmax_files = 2\n", encoding="utf-8")
    config = load_config(root=tmp_path)
    assert config.run.max_files == 2
    assert config.run.branch_prefix == "relic"
    assert config.guards.max_mutants == 12


def test_an_unknown_provider_defaults_to_enabled(tmp_path: Path) -> None:
    config = load_config(root=tmp_path)
    entry = config.provider("something-new")
    assert entry.enabled is True
    assert entry.model == ""


def test_enabled_providers_are_sorted_and_filtered() -> None:
    config = Config(
        path=Path("relic.toml"),
        providers={
            "zeta": ProviderConfig(name="zeta"),
            "alpha": ProviderConfig(name="alpha"),
            "off": ProviderConfig(name="off", enabled=False),
        },
    )
    assert config.enabled_providers() == ["alpha", "zeta"]


def test_a_config_survives_a_save_and_reload(tmp_path: Path) -> None:
    config = Config(
        path=tmp_path / "relic.toml",
        providers={
            "groq": ProviderConfig(
                name="groq",
                enabled=False,
                model="openai/gpt-oss-120b",
                decisions=({"date": "2026-09-14", "action": "disabled"},),
            )
        },
    )
    config.save()

    reloaded = load_config(config.path)

    assert reloaded.providers["groq"].enabled is False
    assert reloaded.providers["groq"].model == "openai/gpt-oss-120b"
    assert reloaded.providers["groq"].decisions[0]["date"] == "2026-09-14"
    assert reloaded.run.max_files == config.run.max_files


def test_saving_creates_the_directory(tmp_path: Path) -> None:
    config = Config(path=tmp_path / "nested" / "deep" / "relic.toml")
    config.save()
    assert config.path.is_file()
    assert "min_mutation_score" in config.path.read_text()


def test_a_written_config_says_that_relic_wrote_it(tmp_path: Path) -> None:
    """A TOML writer cannot keep comments, so it should not drop them silently."""
    config = Config(path=tmp_path / "relic.toml")
    config.save()
    text = config.path.read_text()
    assert text.startswith("# Relic configuration")
    assert "Relic rewrites this file" in text
    assert "scorecard --why" in text
    assert load_config(config.path).run.max_files == 5, "the header does not break parsing"


def test_an_empty_provider_entry_is_written_without_empty_keys(tmp_path: Path) -> None:
    config = Config(path=tmp_path / "relic.toml", providers={"mock": ProviderConfig(name="mock")})
    config.save()
    written = tomllib.loads(config.path.read_text())
    assert written["providers"]["mock"] == {"enabled": True}


def test_a_malformed_provider_entry_is_ignored(tmp_path: Path) -> None:
    (tmp_path / "relic.toml").write_text(
        '[providers]\nbroken = "not a table"\n\n[providers.good]\nenabled = true\n',
        encoding="utf-8",
    )
    config = load_config(root=tmp_path)
    assert "broken" not in config.providers
    assert "good" in config.providers


def test_dotenv_is_read_into_the_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text(
        "# a comment\n"
        "\n"
        'EXAMPLE_KEY="quoted-value"\n'
        "export EXAMPLE_EXPORTED=exported-value\n"
        "EXAMPLE_PLAIN = plain\n"
        "NOT_A_PAIR\n",
        encoding="utf-8",
    )
    for key in ("EXAMPLE_KEY", "EXAMPLE_EXPORTED", "EXAMPLE_PLAIN"):
        monkeypatch.delenv(key, raising=False)

    loaded = load_dotenv(root=tmp_path)

    assert loaded["EXAMPLE_KEY"] == "quoted-value"
    assert loaded["EXAMPLE_EXPORTED"] == "exported-value"
    assert loaded["EXAMPLE_PLAIN"] == "plain"
    assert "NOT_A_PAIR" not in loaded
    assert os.environ["EXAMPLE_KEY"] == "quoted-value"


def test_the_environment_wins_over_the_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / ".env").write_text("EXAMPLE_KEY=from-file\n", encoding="utf-8")
    monkeypatch.setenv("EXAMPLE_KEY", "from-shell")

    load_dotenv(root=tmp_path)

    assert os.environ["EXAMPLE_KEY"] == "from-shell"


def test_an_absent_dotenv_is_not_an_error(tmp_path: Path) -> None:
    assert load_dotenv(root=tmp_path) == {}


def test_a_read_modify_write_cycle_keeps_what_this_version_does_not_model(
    tmp_path: Path,
) -> None:
    """The scorecard edits this file unattended. It must not quietly drop keys.

    `to_dict` enumerated the tables and provider keys it knew about, so a
    `[notifications]` table, a `run.concurrency` and a per-provider
    `api_key_env` were deleted on any eval that produced a decision — while the
    header warned only about comments and the README listed "nothing is
    deleted" as a guarantee.
    """
    path = tmp_path / "relic.toml"
    path.write_text(
        "[run]\n"
        "max_files = 5\n"
        "concurrency = 4\n"
        "\n"
        "[notifications]\n"
        'slack_webhook_env = "TEAM_HOOK"\n'
        "\n"
        "[providers.groq]\n"
        "enabled = true\n"
        'api_key_env = "MY_TEAM_GROQ_KEY"\n'
        "temperature = 0.0\n",
        encoding="utf-8",
    )
    before = tomllib.loads(path.read_text())

    load_config(path).save()
    after = tomllib.loads(path.read_text())

    assert after["run"]["concurrency"] == 4
    assert after["notifications"] == {"slack_webhook_env": "TEAM_HOOK"}
    assert after["providers"]["groq"]["api_key_env"] == "MY_TEAM_GROQ_KEY"
    assert after["providers"]["groq"]["temperature"] == 0.0
    for section, keys in before.items():
        assert section in after
        if isinstance(keys, dict):
            assert set(keys) <= set(after[section]), section


def test_relic_toml_is_found_from_a_file_deep_in_the_repository(tmp_path: Path) -> None:
    """The guards are the product, and they were silently replaced by defaults.

    `load_config` looked beside the target only, so `relic refactor
    src/pkg/thing.py` ran on defaults while the operator's raised
    `min_mutation_score` sat unread at the repository root.
    """
    (tmp_path / ".git").mkdir()
    (tmp_path / "relic.toml").write_text("[guards]\nmin_mutation_score = 0.99\n", encoding="utf-8")
    nested = tmp_path / "src" / "pkg"
    nested.mkdir(parents=True)

    assert load_config(root=nested).guards.min_mutation_score == 0.99


def test_the_search_stops_at_the_repository_root(tmp_path: Path) -> None:
    """It must not wander into a parent project looking for configuration."""
    (tmp_path / "relic.toml").write_text("[guards]\nmin_mutation_score = 0.99\n", encoding="utf-8")
    repo = tmp_path / "inner-repo"
    (repo / ".git").mkdir(parents=True)

    config = load_config(root=repo)

    assert config.guards.min_mutation_score == DEFAULT_MIN_MUTATION_SCORE
    assert config.path == repo / "relic.toml"


def test_dotenv_is_found_from_a_file_deep_in_the_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("DEEP_KEY", raising=False)
    (tmp_path / ".git").mkdir()
    (tmp_path / ".env").write_text("DEEP_KEY=from-the-root\n", encoding="utf-8")
    nested = tmp_path / "src" / "pkg"
    nested.mkdir(parents=True)

    assert load_dotenv(root=nested) == {"DEEP_KEY": "from-the-root"}


def test_the_upward_search_does_not_leave_a_directory_that_is_not_in_a_repository(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Without a repository to bound it, the search walks to the filesystem root.

    A `relic refactor` on a loose file in a scratch directory would then load
    somebody's `$HOME/.env`, which is a surprising way to acquire a provider
    key and spend money.
    """
    monkeypatch.delenv("SOMEBODY_ELSES_KEY", raising=False)
    (tmp_path / ".env").write_text("SOMEBODY_ELSES_KEY=not-yours\n", encoding="utf-8")
    (tmp_path / "relic.toml").write_text("[guards]\nmin_mutation_score = 0.99\n", encoding="utf-8")
    loose = tmp_path / "a" / "b" / "c"
    loose.mkdir(parents=True)

    assert find_upwards(loose, ".env") is None
    assert load_dotenv(root=loose) == {}
    assert load_config(root=loose).guards.min_mutation_score == DEFAULT_MIN_MUTATION_SCORE

    (tmp_path / ".git").mkdir()
    assert find_upwards(loose, ".env") == tmp_path / ".env", "control: a repository bounds it"
