"""Turning results into something a person reads.

Kept apart from the modules that produce the numbers so that formatting can
change without touching measurement, and so the numbers can be asserted on in
tests without parsing a table.
"""

from __future__ import annotations

from dataclasses import dataclass

from relic.ledger import RunLedger
from relic.models import Candidate, FileResult, Outcome
from relic.scorecard import ProviderScore


@dataclass(frozen=True)
class ProviderRow:
    """One line of `relic providers`."""

    name: str
    state: str
    configured: str
    model: str


OUTCOME_LABELS = {
    Outcome.REFACTORED: "applied",
    Outcome.SKIPPED_SAFETY_NET: "skipped, tests failed on the original",
    Outcome.SKIPPED_VACUOUS_TESTS: "skipped, tests caught nothing",
    Outcome.SKIPPED_VERIFICATION: "skipped, refactor changed behaviour",
    Outcome.SKIPPED_NO_IMPROVEMENT: "skipped, no complexity gain",
    Outcome.ERROR: "error",
}


def _table(headers: list[str], rows: list[list[str]]) -> str:
    """A plain fixed-width table. Left-aligns the first column, right the rest."""
    widths = [len(h) for h in headers]
    for row in rows:
        for index, cell in enumerate(row):
            widths[index] = max(widths[index], len(cell))

    def render(cells: list[str]) -> str:
        parts = [cells[0].ljust(widths[0])]
        parts.extend(cell.rjust(widths[index + 1]) for index, cell in enumerate(cells[1:]))
        return "  ".join(parts).rstrip()

    separator = "  ".join("-" * width for width in widths)
    return "\n".join([render(headers), separator, *(render(row) for row in rows)])


def render_candidates(candidates: list[Candidate], *, reasons: bool = False) -> str:
    """The scanner's ranking, and on request the reasons behind each score.

    The reasons were built for every candidate and printed by nothing, while
    two documents said the command prints them. `relic scan --why` is where
    they come out; the plain table stays the plain table.
    """
    if not candidates:
        return "No candidates. Every file was below the complexity floor or excluded."
    rows = [
        [
            candidate.path.name,
            f"{candidate.score:.1f}",
            str(candidate.complexity),
            str(candidate.max_block_complexity),
            str(candidate.lines),
            "yes" if candidate.has_tests else "no",
        ]
        for candidate in candidates
    ]
    table = _table(["file", "score", "complexity", "worst block", "lines", "tested"], rows)
    if not reasons:
        return table
    lines = [table, ""]
    for candidate in candidates:
        lines.append(f"{candidate.path.name}")
        lines.extend(f"    {reason}" for reason in candidate.reasons)
    return "\n".join(lines)


def render_providers(rows: list[ProviderRow], default_name: str) -> str:
    """Every registered provider, and which one a run with no flag would use."""
    table = _table(
        ["provider", "state", "configured", "model"],
        [[row.name, row.state, row.configured, row.model] for row in rows],
    )
    picked = default_name or "none: enable one under [providers] in relic.toml"
    return "\n".join(
        [
            table,
            "",
            "state       whether a run with no --provider picks it",
            "configured  whether Relic has what it needs to build the call. It does",
            "            not contact the provider, so a local server that is not",
            "            running still reads yes",
            "",
            f"a run with no --provider uses: {picked}",
        ]
    )


def render_file_result(result: FileResult) -> str:
    """One line per file, for a run in progress."""
    name = result.path.rsplit("/", maxsplit=1)[-1]
    label = OUTCOME_LABELS[result.outcome]
    if result.outcome.is_success:
        return (
            f"  {name}: {label} "
            f"(complexity {result.complexity_before} -> {result.complexity_after}"
            f"{f', branch {result.branch}' if result.branch else ''})"
        )
    return f"  {name}: {label} - {result.detail}"


def render_run(ledger: RunLedger) -> str:
    """The summary printed when an unattended run finishes."""
    counts = ledger.counts()
    lines = [
        f"run {ledger.run_id}  provider {ledger.provider} ({ledger.model})",
        f"considered {ledger.considered} files, acted on {len(ledger.results)}",
        "",
    ]
    if ledger.budget_spent and ledger.considered > len(ledger.results):
        # Only worth saying when there was more it could have done. The cap is
        # the run's, not the invocation's, so a resume that finds nothing left
        # to spend it on needs to say why rather than print an empty run.
        lines.insert(
            2,
            f"{ledger.considered - len(ledger.results)} candidates left, and this run has "
            f"spent its cap of {ledger.max_files}. Raise --max-files on a resume, or "
            f"start a new run.",
        )
    for outcome, label in OUTCOME_LABELS.items():
        count = counts[outcome.value]
        if count:
            lines.append(f"  {count:>3}  {label}")
    if ledger.refactored:
        lines.append("")
        lines.append("  branches:")
        lines.extend(f"    {r.branch}" for r in ledger.refactored if r.branch)
    tokens = ledger.total_usage.total_tokens
    lines.append("")
    lines.append(f"  tokens: {tokens}" if tokens else "  tokens: 0 (offline provider)")
    lines.append(f"  ledger: {ledger.path}")
    return "\n".join(lines)


def render_scorecard(scores: list[ProviderScore]) -> str:
    """The provider comparison table."""
    if not scores:
        return "No eval records yet. Run `relic eval` first."

    rows = [
        [
            row.provider,
            row.model[:28],
            f"{row.refactored}/{row.attempted}",
            f"{row.success_rate:.0%}",
            f"{row.safety_net_rate:.0%}",
            f"{row.mean_mutation_score:.0%}",
            f"{row.complexity_delta:+d}",
            f"{row.lines_delta:+d}",
            f"{row.wall_time_s:.1f}s",
            str(row.usage.total_tokens),
        ]
        for row in scores
    ]
    headers = [
        "provider",
        "model",
        "applied",
        "success",
        "net ok",
        "mutation",
        "cx",
        "lines",
        "time",
        "tokens",
    ]
    legend = [
        "",
        "success   share of corpus files that cleared all four gates",
        "net ok    share whose generated tests passed on the original file",
        "mutation  mean share of planted defects the generated tests caught",
        "cx        total cyclomatic complexity change across applied files",
        "tokens    0 means an offline provider, not a missing measurement",
    ]
    return "\n".join([_table(headers, rows), *legend])


def render_outcome_breakdown(scores: list[ProviderScore]) -> str:
    """Why each provider's files ended where they did.

    Identified by provider *and* model, the same way the main table is. One
    provider can serve several models, so a provider-only first column makes
    three rows read as the same thing and hides which model produced which
    result.
    """
    if not scores:
        return ""
    rows = [
        [
            row.provider,
            row.model[:28],
            str(row.outcomes[Outcome.REFACTORED.value]),
            str(row.outcomes[Outcome.SKIPPED_SAFETY_NET.value]),
            str(row.outcomes[Outcome.SKIPPED_VACUOUS_TESTS.value]),
            str(row.outcomes[Outcome.SKIPPED_VERIFICATION.value]),
            str(row.outcomes[Outcome.SKIPPED_NO_IMPROVEMENT.value]),
            str(row.outcomes[Outcome.ERROR.value]),
        ]
        for row in scores
    ]
    headers = [
        "provider",
        "model",
        "applied",
        "net failed",
        "vacuous",
        "behaviour",
        "no gain",
        "error",
    ]
    return _table(headers, rows)
