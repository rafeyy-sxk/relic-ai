"""The four gates one file passes through.

Nothing in the working tree is touched until all four have passed. Each gate
answers one question, and a failure at any of them is a skip with a stated
reason, not an error and not a partial write.

    Gate 1  Does the generated suite pass on the ORIGINAL file?
            If it does not, the suite describes something other than this code
            and its verdict on a refactor would be meaningless.

    Gate 2  Does that suite catch planted defects?
            A suite that passes on the original but notices nothing is
            decorative. This is the gate that makes the other three worth
            anything.

    Gate 3  Does the suite still pass on the REFACTORED file?
            The actual safety check, now that the suite is known to be able to
            fail.

    Gate 4  Did complexity actually go down?
            A rewrite that changes nothing measurable is churn, and churn in a
            branch nobody asked for costs review time.

Only then is the file written, on a branch of its own.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from relic.analysis import measure_source
from relic.apply import Application, ApplyFailure, ApplyOptions, apply_result
from relic.characterize import count_tests
from relic.config import Config
from relic.logging_setup import get_logger
from relic.models import FileResult, Outcome, Usage
from relic.mutation import evaluate as evaluate_mutants
from relic.prompts import build_request
from relic.providers.base import Provider, ProviderError
from relic.sandbox import requirements_missing, run_suite_against

logger = get_logger(__name__)


@dataclass(frozen=True)
class PipelineOptions:
    """What a single-file run is allowed to do."""

    dry_run: bool = False
    write_tests: bool = True
    commit: bool = True

    def to_apply_options(self) -> ApplyOptions:
        return ApplyOptions(write_tests=self.write_tests, commit=self.commit)


def refactor_file(
    path: Path,
    provider: Provider,
    config: Config,
    *,
    repo: Path | None = None,
    options: PipelineOptions | None = None,
) -> FileResult:
    """Take one file through every gate. Never raises; always returns a verdict.

    The wrapper is what makes that sentence true rather than intended. `watch`
    calls this in a loop with no handler of its own, so an exception escaping
    here does not cost one file: it costs every remaining file, the ledger's
    finish, and the summary the operator was going to read.
    """
    try:
        return _refactor_file(path, provider, config, repo=repo, options=options)
    except Exception as error:
        logger.exception("unexpected failure", extra={"path": str(path)})
        return FileResult(
            path=str(path),
            outcome=Outcome.ERROR,
            detail=f"unexpected failure: {type(error).__name__}: {error}",
            provider=provider.name,
            model=provider.model,
        )


def _refactor_file(
    path: Path,
    provider: Provider,
    config: Config,
    *,
    repo: Path | None = None,
    options: PipelineOptions | None = None,
) -> FileResult:
    """The gates themselves. Call `refactor_file`."""
    opts = options or PipelineOptions()
    started = time.monotonic()
    module_name = path.stem
    usage = Usage()

    def finish(outcome: Outcome, detail: str, **fields: object) -> FileResult:
        return FileResult(
            path=str(path),
            outcome=outcome,
            detail=detail,
            provider=provider.name,
            model=provider.model,
            usage=usage,
            wall_time_s=time.monotonic() - started,
            **fields,  # type: ignore[arg-type]
        )

    unusable = requirements_missing()
    if unusable:
        return finish(Outcome.ERROR, unusable)

    try:
        original = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as error:
        return finish(Outcome.ERROR, f"could not read the file: {error}")

    before = measure_source(original)
    if not before.parseable:
        return finish(Outcome.ERROR, "the file does not parse")

    # ---- generate the safety net -------------------------------------------
    try:
        generated = provider.complete(build_request("testgen", original, module_name))
        usage = usage + generated.usage
        test_source = generated.text("code")
    except ProviderError as error:
        return finish(Outcome.ERROR, f"test generation failed: {error}")

    tests_generated = count_tests(test_source)
    timeout = config.run.test_timeout_seconds

    # ---- gate 1: the suite has to describe the code as it stands -----------
    baseline = run_suite_against(module_name, original, test_source, timeout=timeout)
    if not baseline.passed:
        return finish(
            Outcome.SKIPPED_SAFETY_NET,
            f"generated tests do not pass on the original ({baseline.summary})",
            lines_before=before.lines,
            complexity_before=before.complexity,
            tests_generated=tests_generated,
            evidence={"safety_net_output": baseline.output},
        )

    # ---- gate 2: the suite has to be able to fail --------------------------
    mutation = evaluate_mutants(
        module_name,
        original,
        test_source,
        limit=config.guards.max_mutants,
        timeout=timeout,
    )
    if mutation.score < config.guards.min_mutation_score:
        return finish(
            Outcome.SKIPPED_VACUOUS_TESTS,
            (
                f"generated tests caught too little: {mutation.summary}, "
                f"below min_mutation_score={config.guards.min_mutation_score:.0%}"
            ),
            lines_before=before.lines,
            complexity_before=before.complexity,
            tests_generated=tests_generated,
            safety_net_passed=True,
            mutation=mutation,
            evidence={"survivors": "; ".join(mutation.survivors)},
        )

    # ---- refactor ----------------------------------------------------------
    try:
        refactored = provider.complete(build_request("refactor", original, module_name))
        usage = usage + refactored.usage
        new_source = refactored.text("code")
        summary = refactored.arguments.get("summary", "")
    except ProviderError as error:
        return finish(
            Outcome.ERROR,
            f"refactoring failed: {error}",
            lines_before=before.lines,
            complexity_before=before.complexity,
            tests_generated=tests_generated,
            safety_net_passed=True,
            mutation=mutation,
        )

    after = measure_source(new_source)
    common = {
        "lines_before": before.lines,
        "lines_after": after.lines,
        "complexity_before": before.complexity,
        "complexity_after": after.complexity,
        "tests_generated": tests_generated,
        "safety_net_passed": True,
        "mutation": mutation,
    }

    if not after.parseable:
        return finish(
            Outcome.SKIPPED_VERIFICATION, "the refactored source does not parse", **common
        )

    # ---- gate 3: behaviour has to be unchanged -----------------------------
    verification = run_suite_against(module_name, new_source, test_source, timeout=timeout)
    if not verification.passed:
        return finish(
            Outcome.SKIPPED_VERIFICATION,
            f"the safety net failed on the refactored file ({verification.summary})",
            **common,
            evidence={"verification_output": verification.output},
        )

    # ---- gate 4: the change has to be worth reviewing ----------------------
    if config.guards.require_complexity_drop and after.complexity >= before.complexity:
        return finish(
            Outcome.SKIPPED_NO_IMPROVEMENT,
            (
                f"complexity did not drop ({before.complexity} -> {after.complexity}); "
                f"nothing worth a branch"
            ),
            **common,
            verification_passed=True,
        )

    if opts.dry_run:
        return finish(
            Outcome.REFACTORED,
            f"dry run: would apply ({before.complexity} -> {after.complexity})",
            **common,
            verification_passed=True,
        )

    applied = apply_result(
        Application(
            path=path,
            new_source=new_source,
            test_source=test_source,
            summary=summary,
            before=before,
            after=after,
            mutation=mutation,
            tests_generated=tests_generated,
        ),
        config=config,
        repo=repo,
        options=opts.to_apply_options(),
    )
    if isinstance(applied, ApplyFailure):
        return finish(Outcome.ERROR, applied.detail, **common, verification_passed=True)
    return finish(
        Outcome.REFACTORED,
        f"complexity {before.complexity} -> {after.complexity}",
        **common,
        verification_passed=True,
        branch=applied or None,
    )
