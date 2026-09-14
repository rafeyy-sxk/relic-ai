"""The mutation guard.

A generated test suite that passes on the original proves nothing on its own. A
suite of `assert True` passes on the original, passes on the refactor, and
protects nothing. The original design trusted exactly that signal, which meant
the safety net could be decorative without anyone noticing.

So before Relic trusts a suite, it attacks it. It plants small semantic defects
in the *original* module, one at a time, and runs the suite against each. A
defect the suite does not notice is a defect a refactor could introduce for
free. If too many survive, the suite is rejected and the file is left alone.

This is the gate that decides whether the safety net is real, and it is the
reason a skipped file is a good outcome rather than a failure.

Mutants come from five operators over the abstract syntax tree, each applied at
exactly one site: comparison flips, arithmetic swaps, numeric constants,
boolean literals and boolean connectives.

A capped run has to spend its budget well. It reserves one site per operator,
so every kind of defect is tried, and then spreads the rest evenly down the
file by line number, so it does not certify a suite against the top of a file
and hand the model the bottom of it. On this repository's own highest-ranked
file that takes the number of top-level symbols receiving a planted defect
from 3 of 13 to 7 of 13.

It is still a sample. Twelve defects cannot reach every function of a
sixty-site file, so a high score says the suite is able to fail, not that it
would catch every possible change.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass

from relic.logging_setup import get_logger
from relic.models import MutationReport
from relic.sandbox import run_suite_against

logger = get_logger(__name__)

DEFAULT_MAX_MUTANTS = 12
MAX_SURVIVORS_REPORTED = 5

# An ordinal no site can ever have, which turns the applier into a read-only
# survey of where the sites are.
NO_SITE = -1

# (line, operator, ordinal)
Site = tuple[int, str, int]

_COMPARISON_FLIPS: dict[type[ast.cmpop], type[ast.cmpop]] = {
    ast.Lt: ast.GtE,
    ast.Gt: ast.LtE,
    ast.LtE: ast.Gt,
    ast.GtE: ast.Lt,
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
}
_ARITHMETIC_SWAPS: dict[type[ast.operator], type[ast.operator]] = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Add,
}
_BOOLEAN_SWAPS: dict[type[ast.boolop], type[ast.boolop]] = {
    ast.And: ast.Or,
    ast.Or: ast.And,
}

COMPARISON = "comparison"
ARITHMETIC = "arithmetic"
CONSTANT = "constant"
BOOLEAN_LITERAL = "boolean-literal"
BOOLEAN_OPERATOR = "boolean-operator"
OPERATORS = (COMPARISON, ARITHMETIC, CONSTANT, BOOLEAN_LITERAL, BOOLEAN_OPERATOR)


@dataclass(frozen=True)
class Mutant:
    """One planted defect: the changed source plus what was changed."""

    operator: str
    description: str
    source: str


def _is_arithmetic_site(node: ast.AST) -> bool:
    return isinstance(node, ast.BinOp | ast.AugAssign) and type(node.op) in _ARITHMETIC_SWAPS


def _is_boolean_operator_site(node: ast.AST) -> bool:
    return isinstance(node, ast.BoolOp) and type(node.op) in _BOOLEAN_SWAPS


class _Applier(ast.NodeTransformer):
    """Applies one operator at one ordinal, leaving every other site alone.

    It also records the line of every site it walked past, in ordinal order.
    Run with `ordinal=NO_SITE` it mutates nothing and becomes the site survey,
    which is why the planner and the mutator can never disagree about how many
    sites a file has or where they are.
    """

    def __init__(self, operator: str, ordinal: int) -> None:
        self.operator = operator
        self.ordinal = ordinal
        self.sites: list[int] = []
        self.description = ""

    def _claim(self, node: ast.AST) -> bool:
        matched = len(self.sites) == self.ordinal
        self.sites.append(getattr(node, "lineno", 0))
        return matched

    def visit_Compare(self, node: ast.Compare) -> ast.AST:
        self.generic_visit(node)
        if self.operator != COMPARISON:
            return node
        for index, operation in enumerate(node.ops):
            replacement = _COMPARISON_FLIPS.get(type(operation))
            if replacement is None or not self._claim(node):
                continue
            self.description = f"{type(operation).__name__} -> {replacement.__name__}"
            node.ops[index] = replacement()
        return node

    def visit_BinOp(self, node: ast.BinOp) -> ast.AST:
        self.generic_visit(node)
        return self._swap_arithmetic(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> ast.AST:
        self.generic_visit(node)
        return self._swap_arithmetic(node)

    def _swap_arithmetic(self, node: ast.BinOp | ast.AugAssign) -> ast.AST:
        if self.operator != ARITHMETIC:
            return node
        replacement = _ARITHMETIC_SWAPS.get(type(node.op))
        if replacement is None or not self._claim(node):
            return node
        self.description = f"{type(node.op).__name__} -> {replacement.__name__}"
        node.op = replacement()
        return node

    def visit_BoolOp(self, node: ast.BoolOp) -> ast.AST:
        self.generic_visit(node)
        if self.operator != BOOLEAN_OPERATOR:
            return node
        replacement = _BOOLEAN_SWAPS.get(type(node.op))
        if replacement is None or not self._claim(node):
            return node
        self.description = f"{type(node.op).__name__} -> {replacement.__name__}"
        node.op = replacement()
        return node

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        value = node.value
        if self.operator == BOOLEAN_LITERAL and isinstance(value, bool) and self._claim(node):
            self.description = f"{value} -> {not value}"
            return ast.Constant(value=not value)
        if (
            self.operator == CONSTANT
            and isinstance(value, int | float)
            and not isinstance(value, bool)
            and self._claim(node)
        ):
            mutated = value + 1
            self.description = f"{value} -> {mutated}"
            return ast.Constant(value=mutated)
        return node


def survey(source: str) -> list[Site]:
    """Every site the operators could be applied at, in source-line order.

    A site is `(line, operator, ordinal)`. The ordinal is what `_Applier` will
    count to, so the planner names sites in exactly the terms the mutator
    understands them in.
    """
    sites: list[Site] = []
    for operator in OPERATORS:
        survey_pass = _Applier(operator, NO_SITE)
        survey_pass.visit(ast.parse(source))
        sites.extend((line, operator, ordinal) for ordinal, line in enumerate(survey_pass.sites))
    sites.sort()
    return sites


def _evenly(sites: list[Site], take: int) -> list[Site]:
    """`take` sites spread evenly down the list, first one included."""
    if take <= 0 or not sites:
        return []
    if take >= len(sites):
        return list(sites)
    step = len(sites) / take
    return [sites[int(index * step)] for index in range(take)]


def plan_sites(source: str, limit: int = DEFAULT_MAX_MUTANTS) -> list[Site]:
    """Choose which sites a capped run plants defects at.

    Two things have to be true at once. Every kind of defect should be tried,
    or the score says nothing about whole classes of change; and the defects
    should be spread down the file, or a capped run certifies a suite against
    the top of it and hands the model the rest. So one site per operator is
    reserved first, taken from the middle of that operator's own range, and the
    remaining budget is spread evenly over everything left.
    """
    try:
        sites = survey(source)
    except SyntaxError:
        return []
    if not sites or limit <= 0:
        return []
    if len(sites) <= limit:
        return sites

    chosen: list[Site] = []
    for operator in OPERATORS:
        of_this_kind = [site for site in sites if site[1] == operator]
        if of_this_kind and len(chosen) < limit:
            chosen.append(of_this_kind[len(of_this_kind) // 2])
    remaining = [site for site in sites if site not in chosen]
    chosen.extend(_evenly(remaining, min(limit - len(chosen), len(remaining))))
    chosen.sort()
    return chosen


def generate_mutants(source: str, limit: int = DEFAULT_MAX_MUTANTS) -> list[Mutant]:
    """Plant up to `limit` single-site defects, spread across the whole file."""
    plan = plan_sites(source, limit)
    if not plan:
        return []
    # The original, put through the same unparse, so a "mutant" that came back
    # byte-identical can be recognised and dropped rather than reported to the
    # user as an uncaught defect. `value + 1` is a no-op on a float past 2**53.
    baseline = ast.unparse(ast.parse(source))

    mutants: list[Mutant] = []
    for _, operator, index in plan:
        tree = ast.parse(source)
        applier = _Applier(operator, index)
        mutated = applier.visit(tree)
        if not applier.description:
            continue
        ast.fix_missing_locations(mutated)
        try:
            mutated_source = ast.unparse(mutated)
        except (ValueError, AttributeError):  # pragma: no cover - unparse is total here
            continue
        if mutated_source == baseline:
            continue
        mutants.append(
            Mutant(
                operator=operator,
                description=f"{operator}: {applier.description}",
                source=mutated_source + "\n",
            )
        )
    return mutants


def evaluate(
    module_name: str,
    source: str,
    test_source: str,
    *,
    limit: int = DEFAULT_MAX_MUTANTS,
    timeout: int = 120,
) -> MutationReport:
    """Run the suite against each mutant and count how many it caught.

    A mutant is killed when the suite fails against it. A mutant that makes the
    module unimportable also counts as killed, because the suite still reported
    a problem rather than passing over a changed module — that is a weaker kind
    of kill than a failed assertion and it is worth knowing about.

    A mutant whose run times out is counted separately and left out of the
    score entirely. The suite never judged it, so neither a kill nor a survival
    would be true.
    """
    mutants = generate_mutants(source, limit=limit)
    if not mutants:
        return MutationReport(total=0, killed=0)

    killed = 0
    timed_out = 0
    survivors: list[str] = []
    for mutant in mutants:
        run = run_suite_against(module_name, mutant.source, test_source, timeout=timeout)
        if run.timed_out:
            timed_out += 1
        elif run.passed:
            survivors.append(mutant.description)
        else:
            killed += 1

    logger.debug(
        "mutation guard finished",
        extra={
            "module": module_name,
            "total": len(mutants) - timed_out,
            "killed": killed,
            "timed_out": timed_out,
        },
    )
    return MutationReport(
        total=len(mutants) - timed_out,
        killed=killed,
        survivors=tuple(survivors[:MAX_SURVIVORS_REPORTED]),
        timed_out=timed_out,
    )
