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
boolean literals and boolean connectives. Sites are taken in source order and
interleaved across operators, so a capped run still samples the whole file
rather than exhausting one operator at the top of it.
"""

from __future__ import annotations

import ast
from collections.abc import Callable
from dataclasses import dataclass

from relic.logging_setup import get_logger
from relic.models import MutationReport
from relic.sandbox import run_suite_against

logger = get_logger(__name__)

DEFAULT_MAX_MUTANTS = 12
MAX_SURVIVORS_REPORTED = 5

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


def _site_count(tree: ast.AST, operator: str) -> int:
    """How many places this operator could be applied."""
    if operator == COMPARISON:
        return sum(
            1
            for node in ast.walk(tree)
            if isinstance(node, ast.Compare)
            for op in node.ops
            if type(op) in _COMPARISON_FLIPS
        )
    predicate = _SITE_PREDICATES[operator]
    return sum(1 for node in ast.walk(tree) if predicate(node))


def _is_arithmetic_site(node: ast.AST) -> bool:
    return isinstance(node, ast.BinOp | ast.AugAssign) and type(node.op) in _ARITHMETIC_SWAPS


def _is_boolean_operator_site(node: ast.AST) -> bool:
    return isinstance(node, ast.BoolOp) and type(node.op) in _BOOLEAN_SWAPS


def _is_mutable_number(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Constant)
        and isinstance(node.value, int | float)
        and not isinstance(node.value, bool)
    )


def _is_boolean(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, bool)


_SITE_PREDICATES: dict[str, Callable[[ast.AST], bool]] = {
    ARITHMETIC: _is_arithmetic_site,
    CONSTANT: _is_mutable_number,
    BOOLEAN_LITERAL: _is_boolean,
    BOOLEAN_OPERATOR: _is_boolean_operator_site,
}


class _Applier(ast.NodeTransformer):
    """Applies one operator at one ordinal, leaving every other site alone."""

    def __init__(self, operator: str, ordinal: int) -> None:
        self.operator = operator
        self.ordinal = ordinal
        self.seen = 0
        self.description = ""

    def _claim(self) -> bool:
        matched = self.seen == self.ordinal
        self.seen += 1
        return matched

    def visit_Compare(self, node: ast.Compare) -> ast.AST:
        self.generic_visit(node)
        if self.operator != COMPARISON:
            return node
        for index, operation in enumerate(node.ops):
            replacement = _COMPARISON_FLIPS.get(type(operation))
            if replacement is None or not self._claim():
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
        if replacement is None or not self._claim():
            return node
        self.description = f"{type(node.op).__name__} -> {replacement.__name__}"
        node.op = replacement()
        return node

    def visit_BoolOp(self, node: ast.BoolOp) -> ast.AST:
        self.generic_visit(node)
        if self.operator != BOOLEAN_OPERATOR:
            return node
        replacement = _BOOLEAN_SWAPS.get(type(node.op))
        if replacement is None or not self._claim():
            return node
        self.description = f"{type(node.op).__name__} -> {replacement.__name__}"
        node.op = replacement()
        return node

    def visit_Constant(self, node: ast.Constant) -> ast.AST:
        value = node.value
        if self.operator == BOOLEAN_LITERAL and isinstance(value, bool) and self._claim():
            self.description = f"{value} -> {not value}"
            return ast.Constant(value=not value)
        if (
            self.operator == CONSTANT
            and isinstance(value, int | float)
            and not isinstance(value, bool)
            and self._claim()
        ):
            mutated = value + 1
            self.description = f"{value} -> {mutated}"
            return ast.Constant(value=mutated)
        return node


def generate_mutants(source: str, limit: int = DEFAULT_MAX_MUTANTS) -> list[Mutant]:
    """Plant up to `limit` single-site defects, spread across the operators."""
    try:
        reference = ast.parse(source)
    except SyntaxError:
        return []

    plan: list[tuple[str, int]] = []
    counts = {operator: _site_count(reference, operator) for operator in OPERATORS}
    ordinal = 0
    while len(plan) < limit and any(ordinal < counts[op] for op in OPERATORS):
        for operator in OPERATORS:
            if ordinal < counts[operator] and len(plan) < limit:
                plan.append((operator, ordinal))
        ordinal += 1

    mutants: list[Mutant] = []
    for operator, index in plan:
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
    a problem rather than passing over a changed module.
    """
    mutants = generate_mutants(source, limit=limit)
    if not mutants:
        return MutationReport(total=0, killed=0)

    killed = 0
    survivors: list[str] = []
    for mutant in mutants:
        run = run_suite_against(module_name, mutant.source, test_source, timeout=timeout)
        if run.passed:
            survivors.append(mutant.description)
        else:
            killed += 1

    logger.debug(
        "mutation guard finished",
        extra={"module": module_name, "total": len(mutants), "killed": killed},
    )
    return MutationReport(
        total=len(mutants), killed=killed, survivors=tuple(survivors[:MAX_SURVIVORS_REPORTED])
    )
