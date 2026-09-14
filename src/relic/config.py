"""Configuration: a single `relic.toml`, plus `.env` for secrets.

Three rules shape this module.

1. Secrets live in the environment, never in `relic.toml`. `relic.toml` is
   committed; `.env` is not.
2. `relic.toml` is machine-writable. The scorecard disables a provider by
   editing it and appending a dated decision record, so the file has to survive
   a read/modify/write cycle without losing anything. It keeps the whole
   document it read and writes its own values back over it, because enumerating
   the keys it knows about silently deleted the ones it did not: a
   `[notifications]` table, a `run.concurrency`, a per-provider `api_key_env`.
   Comments are the one thing a TOML writer genuinely cannot keep, and the
   generated header says so.
3. Both files are searched for upwards. A guard is only a guard if it applies
   to the file being worked on, and looking beside the target meant
   `relic refactor src/pkg/thing.py` silently ran on defaults while the
   operator's raised `min_mutation_score` sat at the repository root.
"""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import tomli_w

from relic.models import DEFAULT_MIN_MUTATION_SCORE

CONFIG_FILENAME = "relic.toml"
ENV_FILENAME = ".env"

GENERATED_HEADER = """\
# Relic configuration. Secrets live in .env, never here.
#
# Relic rewrites this file when the scorecard retires a provider, and a TOML
# writer cannot keep comments, so anything you add here is lost on that write.
# The reasoning behind any `enabled = false` below is in its `decisions` list;
# `relic scorecard --why <provider>` prints it back.
"""


@dataclass(frozen=True)
class RunConfig:
    """Limits that apply to an unattended run."""

    max_files: int = 5
    branch_prefix: str = "relic"
    test_timeout_seconds: int = 120


@dataclass(frozen=True)
class ScannerConfig:
    """Which files the agent is allowed to consider, and how it ranks them."""

    max_file_lines: int = 400
    min_complexity: int = 5
    exclude: tuple[str, ...] = (
        ".git",
        ".venv",
        "venv",
        "node_modules",
        "build",
        "dist",
        "__pycache__",
        "migrations",
        "tests",
        "evals/corpus",
    )


@dataclass(frozen=True)
class GuardConfig:
    """The gates a refactor must clear before any file is written."""

    min_mutation_score: float = DEFAULT_MIN_MUTATION_SCORE
    max_mutants: int = 12
    require_complexity_drop: bool = True


@dataclass(frozen=True)
class EvalConfig:
    """Where the corpus lives and when a provider has earned a verdict."""

    corpus_dir: str = "evals/corpus"
    results_dir: str = "evals/results"
    min_success_rate: float = 0.60
    min_samples: int = 4


@dataclass(frozen=True)
class ProviderConfig:
    """One provider entry. `decisions` is an append-only audit trail."""

    name: str
    enabled: bool = True
    model: str = ""
    base_url: str = ""
    decisions: tuple[dict[str, Any], ...] = ()


@dataclass
class Config:
    """The whole configuration, plus the path and the document it came from."""

    path: Path
    run: RunConfig = field(default_factory=RunConfig)
    scanner: ScannerConfig = field(default_factory=ScannerConfig)
    guards: GuardConfig = field(default_factory=GuardConfig)
    eval: EvalConfig = field(default_factory=EvalConfig)
    providers: dict[str, ProviderConfig] = field(default_factory=dict)
    # Everything the file held, exactly as parsed. Kept so a machine write can
    # put back what this version does not model.
    raw: dict[str, Any] = field(default_factory=dict)

    def provider(self, name: str) -> ProviderConfig:
        """Return a provider entry, defaulting to an enabled empty one."""
        return self.providers.get(name, ProviderConfig(name=name))

    def enabled_providers(self) -> list[str]:
        return sorted(name for name, p in self.providers.items() if p.enabled)

    def to_dict(self) -> dict[str, Any]:
        raw_providers = _section(self.raw, "providers")
        providers: dict[str, Any] = {}
        for name, p in sorted(self.providers.items()):
            entry: dict[str, Any] = {"enabled": p.enabled}
            if p.model:
                entry["model"] = p.model
            if p.base_url:
                entry["base_url"] = p.base_url
            if p.decisions:
                entry["decisions"] = [dict(d) for d in p.decisions]
            providers[name] = _keeping_unknowns(entry, raw_providers.get(name))
        # A provider entry this version could not parse — a list where a table
        # belongs, say — is still the operator's text, and dropping it silently
        # is the same defect as dropping a key. (A `providers` key that is not a
        # table at all is replaced: there is nowhere to write a decision to.)
        providers = _keeping_unknowns(providers, raw_providers)
        known: dict[str, Any] = {
            "run": {
                "max_files": self.run.max_files,
                "branch_prefix": self.run.branch_prefix,
                "test_timeout_seconds": self.run.test_timeout_seconds,
            },
            "scanner": {
                "max_file_lines": self.scanner.max_file_lines,
                "min_complexity": self.scanner.min_complexity,
                "exclude": list(self.scanner.exclude),
            },
            "guards": {
                "min_mutation_score": self.guards.min_mutation_score,
                "max_mutants": self.guards.max_mutants,
                "require_complexity_drop": self.guards.require_complexity_drop,
            },
            "eval": {
                "corpus_dir": self.eval.corpus_dir,
                "results_dir": self.eval.results_dir,
                "min_success_rate": self.eval.min_success_rate,
                "min_samples": self.eval.min_samples,
            },
            "providers": providers,
        }
        for section in ("run", "scanner", "guards", "eval"):
            known[section] = _keeping_unknowns(known[section], _section(self.raw, section))
        return _keeping_unknowns(known, self.raw)

    def save(self) -> None:
        """Write the config back, creating parent directories as needed.

        A TOML writer cannot preserve comments, so a machine write drops any
        that were in the file. Rather than do that silently, every written file
        carries a header saying what rewrote it and where the reasoning is.
        """
        self.path.parent.mkdir(parents=True, exist_ok=True)
        body = tomli_w.dumps(self.to_dict())
        self.path.write_text(f"{GENERATED_HEADER}\n{body}", encoding="utf-8")


def _section(data: dict[str, Any], key: str) -> dict[str, Any]:
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def _keeping_unknowns(known: dict[str, Any], raw: Any) -> dict[str, Any]:
    """`known` wins; anything else the file had is carried through unchanged."""
    if not isinstance(raw, dict):
        return known
    return {**known, **{key: value for key, value in raw.items() if key not in known}}


def repository_root(start: Path) -> Path | None:
    """The nearest ancestor holding a `.git`, or None. A worktree's is a file."""
    for directory in (start, *start.parents):
        if (directory / ".git").exists():
            return directory
    return None


def find_upwards(base: Path, filename: str) -> Path | None:
    """The nearest `filename` at or above `base`, bounded by the repository.

    The search only leaves the starting directory when there is a repository to
    bound it. Without that it walks to the filesystem root, and a `relic
    refactor` on a loose file in a scratch directory quietly loads somebody's
    `$HOME/.env` — which is a surprising way to acquire a provider key and
    spend money.
    """
    start = (base if base.is_dir() else base.parent).resolve()
    ceiling = repository_root(start) or start
    for directory in (start, *start.parents):
        candidate = directory / filename
        if candidate.is_file():
            return candidate
        if directory == ceiling:
            break
    return None


def _as_str_tuple(value: Any, fallback: tuple[str, ...]) -> tuple[str, ...]:
    if isinstance(value, list):
        return tuple(str(item) for item in value)
    return fallback


def load_config(path: Path | None = None, root: Path | None = None) -> Config:
    """Load `relic.toml`, falling back to defaults for anything absent."""
    base = root or Path.cwd()
    config_path = path or find_upwards(base, CONFIG_FILENAME) or base / CONFIG_FILENAME
    if not config_path.is_file():
        return Config(path=config_path)

    data: dict[str, Any] = tomllib.loads(config_path.read_text(encoding="utf-8"))
    run_data, scan_data = _section(data, "run"), _section(data, "scanner")
    guard_data, eval_data = _section(data, "guards"), _section(data, "eval")
    defaults = ScannerConfig()

    providers: dict[str, ProviderConfig] = {}
    for name, raw in _section(data, "providers").items():
        if not isinstance(raw, dict):
            continue
        decisions = raw.get("decisions")
        providers[name] = ProviderConfig(
            name=name,
            enabled=bool(raw.get("enabled", True)),
            model=str(raw.get("model", "")),
            base_url=str(raw.get("base_url", "")),
            decisions=tuple(d for d in decisions if isinstance(d, dict))
            if isinstance(decisions, list)
            else (),
        )

    return Config(
        path=config_path,
        run=RunConfig(
            max_files=int(run_data.get("max_files", 5)),
            branch_prefix=str(run_data.get("branch_prefix", "relic")),
            test_timeout_seconds=int(run_data.get("test_timeout_seconds", 120)),
        ),
        scanner=ScannerConfig(
            max_file_lines=int(scan_data.get("max_file_lines", 400)),
            min_complexity=int(scan_data.get("min_complexity", 5)),
            exclude=_as_str_tuple(scan_data.get("exclude"), defaults.exclude),
        ),
        guards=GuardConfig(
            min_mutation_score=float(
                guard_data.get("min_mutation_score", DEFAULT_MIN_MUTATION_SCORE)
            ),
            max_mutants=int(guard_data.get("max_mutants", 12)),
            require_complexity_drop=bool(guard_data.get("require_complexity_drop", True)),
        ),
        eval=EvalConfig(
            corpus_dir=str(eval_data.get("corpus_dir", "evals/corpus")),
            results_dir=str(eval_data.get("results_dir", "evals/results")),
            min_success_rate=float(eval_data.get("min_success_rate", 0.60)),
            min_samples=int(eval_data.get("min_samples", 4)),
        ),
        providers=providers,
        raw=data,
    )


def load_dotenv(path: Path | None = None, root: Path | None = None) -> dict[str, str]:
    """Read `.env` into `os.environ` without overwriting anything already set.

    Deliberately small: `KEY=value` lines, `#` comments, optional surrounding
    quotes. An existing environment variable always wins, so a shell export
    beats the file.
    """
    base = root or Path.cwd()
    env_path = path or find_upwards(base, ENV_FILENAME) or base / ENV_FILENAME
    loaded: dict[str, str] = {}
    if not env_path.is_file():
        return loaded

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.removeprefix("export ").strip()
        value = value.strip().strip('"').strip("'")
        if not key:
            continue
        loaded[key] = value
        os.environ.setdefault(key, value)
    return loaded
