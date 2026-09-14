"""The command line.

Deliberately thin. Every command resolves configuration, builds a provider,
calls one function from the module that owns the work, and prints the result.
Nothing here decides anything.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Annotated

import typer

from relic import __version__
from relic.config import Config, ProviderConfig, load_config, load_dotenv
from relic.evaluator import EvalError, load_records, run_eval, save_record
from relic.gitops import is_repo, relic_branch, repo_root
from relic.ledger import new_run_id
from relic.logging_setup import setup_logging
from relic.models import Outcome
from relic.pipeline import PipelineOptions, refactor_file
from relic.providers import (
    ProviderError,
    build,
    build_from_config,
    registered_names,
    usable_providers,
)
from relic.providers.base import Provider
from relic.reporting import (
    ProviderRow,
    render_candidates,
    render_file_result,
    render_outcome_breakdown,
    render_providers,
    render_run,
    render_scorecard,
)
from relic.scanner import scan
from relic.scorecard import (
    ACTION_DISABLED,
    ACTION_MODEL_ADOPTED,
    ACTION_REENABLED,
    apply_thresholds,
    explain,
    load_scores,
    retired_by_relic,
)
from relic.watcher import WatchError, WatchOptions, watch

app = typer.Typer(
    name="relic",
    help="Refactor legacy Python behind a mutation-tested safety net.",
    add_completion=False,
    no_args_is_help=True,
)

# Empty means "whatever relic.toml says", which is what makes the scorecard's
# decisions reach a real run. A name given on the command line always wins, so
# a retired provider is still runnable on purpose — that is the whole content
# of "disabled means not picked by default, not unavailable".
DEFAULT_PROVIDER = ""

# What a run falls back to when nothing has been configured at all. It needs no
# key and no network, so a first run in a directory with no relic.toml works.
OFFLINE_PROVIDER = "mock"

ACTION_SENTENCE = {
    ACTION_DISABLED: "disabled in",
    ACTION_REENABLED: "re-enabled in",
    ACTION_MODEL_ADOPTED: "switched to its best measured model in",
}

PathArg = Annotated[Path, typer.Argument(help="Path to work on.")]
ProviderOpt = Annotated[str, typer.Option("--provider", "-p", help="Provider name.")]
ModelOpt = Annotated[str, typer.Option("--model", "-m", help="Override the model id.")]
LogLevelOpt = Annotated[str, typer.Option("--log-level", help="DEBUG, INFO, WARNING, ERROR.")]


def default_provider(config: Config) -> str:
    """The provider a run with no `--provider` uses.

    A `[providers]` table is a set of decisions and they govern: the first
    enabled entry that is configured well enough to be called. A config that
    lists none of them, or no config at all, has made no decision, so the
    keyless offline provider answers instead of an error — that is the
    zero-config first run in a directory with nothing in it, and it has to keep
    working.

    Raises:
        ProviderError: providers are configured and none of them is usable.
    """
    if not config.providers:
        return OFFLINE_PROVIDER
    usable = usable_providers(config)
    if not usable:
        raise ProviderError(
            "No enabled provider is configured. Enable one under [providers] in "
            f"{config.path.name} and set its key, or run with --provider "
            f"{OFFLINE_PROVIDER} to stay offline."
        )
    return usable[0]


def _bootstrap(
    root: Path, provider_name: str, model: str, log_level: str, *, quiet: bool = True
) -> tuple[Config, Provider, str]:
    """Load .env and relic.toml, then build the provider a run should use.

    Raises:
        ProviderError: the name is not registered, or nothing is enabled.
    """
    load_dotenv(root=root)
    config = load_config(root=root)
    setup_logging(log_level, quiet=quiet)
    name = provider_name or default_provider(config)
    return config, build(name, _entry(config, name, model)), name


def _entry(config: Config, name: str, model: str) -> ProviderConfig:
    """This provider's config, with `--model` applied for this run only.

    Writing the override into `config.providers` was a leak: `relic eval`
    saves the config whenever a decision fires, so a one-off
    `-p groq -m some-model` persisted that model into the committed file.
    """
    entry = config.provider(name)
    return replace(entry, model=model) if model else entry


def _source(config: Config) -> str:
    """Where the provider choice came from, without claiming a file that is absent."""
    return config.path.name if config.path.is_file() else "the built-in defaults"


def _fail(message: str) -> None:
    typer.secho(message, err=True, fg=typer.colors.RED)
    raise typer.Exit(code=1)


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(f"relic {__version__}")


@app.command()
def providers() -> None:
    """List every registered provider, and which one a plain run would use."""
    load_dotenv()
    config = load_config()
    rows = []
    for name in registered_names():
        entry = config.provider(name)
        try:
            instance = build_from_config(name, config)
            configured = "yes" if instance.available() else "no key"
            model = instance.model
        except ProviderError as error:  # pragma: no cover - registry is complete
            configured, model = f"error: {error}", ""
        rows.append(
            ProviderRow(
                name=name,
                state="enabled" if entry.enabled else "disabled",
                configured=configured,
                model=model,
            )
        )
    try:
        picked = default_provider(config)
    except ProviderError:
        picked = ""
    typer.echo(render_providers(rows, picked))


@app.command(name="scan")
def scan_command(
    path: PathArg = Path(),
    limit: Annotated[int, typer.Option("--limit", "-n", help="Show this many.")] = 20,
    why: Annotated[bool, typer.Option("--why", help="Print each score's reasons.")] = False,
    log_level: LogLevelOpt = "INFO",
) -> None:
    """Rank the files an agent would work on, and why.

    `--log-level DEBUG` adds the files that were rejected and what rejected
    them. Those went to a logger with no handler attached, so nothing printed
    them at any level.
    """
    setup_logging(log_level, console_level=log_level)
    config = load_config(root=path)
    candidates = scan(path.resolve(), config.scanner, limit=limit)
    typer.echo(render_candidates(candidates, reasons=why))


@app.command(name="refactor")
def refactor_command(
    path: PathArg,
    provider: ProviderOpt = DEFAULT_PROVIDER,
    model: ModelOpt = "",
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Decide, write nothing.")] = False,
    log_level: LogLevelOpt = "INFO",
) -> None:
    """Take one file through all four gates."""
    if not path.is_file():
        _fail(f"{path} is not a file.")
    root = path.resolve().parent
    try:
        config, instance, name = _bootstrap(root, provider, model, log_level)
    except ProviderError as error:
        _fail(str(error))
        return
    if not provider:
        typer.echo(f"using provider {name} ({instance.model}) from {_source(config)}")

    repo = repo_root(root) if is_repo(root) else None
    if repo is not None:
        stranded = relic_branch(repo, config.run.branch_prefix)
        if stranded:
            _fail(
                f"the checkout is on {stranded}, which Relic created. A previous run was "
                f"interrupted before it could return. Run: git checkout <your branch>"
            )
    result = refactor_file(
        path.resolve(),
        instance,
        config,
        repo=repo,
        options=PipelineOptions(dry_run=dry_run),
    )
    typer.echo(render_file_result(result))
    if result.mutation is not None:
        typer.echo(f"  safety net: {result.mutation.summary}")
    if result.outcome is Outcome.ERROR:
        raise typer.Exit(code=1)


@app.command(name="watch")
def watch_command(
    path: PathArg = Path(),
    provider: ProviderOpt = DEFAULT_PROVIDER,
    model: ModelOpt = "",
    max_files: Annotated[int, typer.Option("--max-files", help="Cap this run.")] = 0,
    dry_run: Annotated[bool, typer.Option("--dry-run", help="Decide, write nothing.")] = False,
    resume: Annotated[str, typer.Option("--resume", help="Continue a run id.")] = "",
    log_level: LogLevelOpt = "INFO",
) -> None:
    """Work through a repository unattended, one branch per file."""
    root = path.resolve()
    try:
        config, instance, name = _bootstrap(root, provider, model, log_level)
    except ProviderError as error:
        _fail(str(error))
        return
    if not provider:
        typer.echo(f"using provider {name} ({instance.model}) from {_source(config)}")

    # The full trace goes to the JSON log; the console shows the per-file lines
    # below plus anything that actually needs attention. The run id is minted
    # here rather than inside the ledger, because `setup_logging` needs it to
    # open the file and a fresh run used to reach it as None — which is why
    # `.relic/logs/` only ever appeared on the resume path.
    run_id = resume or new_run_id()
    setup_logging(
        log_level,
        run_id=run_id,
        log_dir=root / ".relic/logs",
        console_level="WARNING",
    )
    try:
        ledger = watch(
            root,
            instance,
            config,
            WatchOptions(
                max_files=max_files or None,
                dry_run=dry_run,
                resume=resume or None,
                run_id=run_id,
            ),
            on_result=lambda result: typer.echo(render_file_result(result)),
        )
    except WatchError as error:
        _fail(str(error))
        return
    typer.echo("")
    typer.echo(render_run(ledger))
    if ledger.counts()[Outcome.ERROR.value]:
        # An unattended run is usually something else's subprocess. Exiting
        # zero on a run where files errored tells a cron job it succeeded.
        raise typer.Exit(code=1)


@app.command(name="eval")
def eval_command(
    provider: Annotated[str, typer.Option("--provider", "-p", help="One provider.")] = "",
    model: ModelOpt = "",
    limit: Annotated[int, typer.Option("--limit", "-n", help="Corpus files to use.")] = 0,
    log_level: LogLevelOpt = "INFO",
) -> None:
    """Score providers over the corpus and store the results."""
    load_dotenv()
    config = load_config()
    setup_logging(log_level, quiet=False)
    # Retired providers are re-measured, not forgotten. Excluding them made the
    # advertised automatic re-enable unreachable: a provider Relic never runs
    # can never improve the record that would reverse the decision.
    retired = [] if provider else retired_by_relic(config)
    names = [provider] if provider else config.enabled_providers() + retired
    if not names:
        _fail("No providers are enabled. Add one under [providers] in relic.toml.")

    results_dir = Path(config.eval.results_dir)
    scored = 0
    for name in names:
        try:
            instance = build(name, _entry(config, name, model))
            if not instance.available():
                typer.echo(f"{name}: skipped, not configured")
                continue
            if name in retired:
                typer.echo(f"{name}: retired, re-measuring to see if it has earned its way back")
            record = run_eval(instance, config, limit=limit or None)
        except (ProviderError, EvalError) as error:
            typer.secho(f"{name}: {error}", err=True, fg=typer.colors.YELLOW)
            continue
        scored += 1
        path = save_record(record, results_dir)
        typer.echo(f"{name}: {len(record.results)} files scored -> {path}")

    if scored == 0:
        typer.secho(
            "Nothing ran. Every enabled provider needs a key that is not set.\n"
            "Add one to .env, or score the offline baseline with: relic eval --provider mock",
            err=True,
            fg=typer.colors.YELLOW,
        )
        raise typer.Exit(code=1)

    scores = load_scores(results_dir)
    decisions = apply_thresholds(config, scores)
    typer.echo("")
    typer.echo(render_scorecard(scores))
    for decision in decisions:
        # It used to say "disabled" for every action, including a re-enable,
        # so the one user-visible surface of that feature reported the opposite
        # of what it had just written to the file.
        sentence = ACTION_SENTENCE.get(decision.action, f"{decision.action} in")
        typer.secho(
            f"\n{decision.provider} {sentence} {config.path.name}: {decision.reason}",
            fg=typer.colors.YELLOW,
        )
        typer.echo(f"Run `relic scorecard --why {decision.provider}` for the record.")


@app.command(name="scorecard")
def scorecard_command(
    why: Annotated[str, typer.Option("--why", help="Explain one provider's state.")] = "",
    breakdown: Annotated[bool, typer.Option("--breakdown", help="Per-outcome counts.")] = False,
) -> None:
    """Print the stored provider results."""
    config = load_config()
    if why:
        typer.echo(explain(config, why))
        return

    results_dir = Path(config.eval.results_dir)
    scores = load_scores(results_dir)
    typer.echo(render_scorecard(scores))
    if breakdown and scores:
        typer.echo("")
        typer.echo(render_outcome_breakdown(scores))
    if not load_records(results_dir):
        raise typer.Exit(code=1)


if __name__ == "__main__":  # pragma: no cover
    app()
