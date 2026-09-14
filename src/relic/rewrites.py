"""Deterministic, behaviour-preserving source rewrites.

These power the offline `mock` provider, which lets the whole pipeline run with
no key, no network and no variance. Each rewrite recognises one classic legacy
shape and replaces it with the builtin that expresses it, which is exactly the
kind of edit that removes a branch and drops cyclomatic complexity.

A rewrite fires only when its preconditions hold. `mock-naive` deliberately
drops two of those preconditions, so it produces plausible-looking code that
changes behaviour. That is not an accident: it gives the test suite, the
mutation guard and the scorecard a provider that genuinely fails, and it is how
the auto-disable path is exercised end to end.

`ast.unparse` reformats the module and does not carry comments through, so the
mock's output is normalised source rather than a minimal diff.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
from typing import TypeVar

__all__ = ["RewriteResult", "refactor_source"]

_Block = TypeVar("_Block", bound=ast.AST)


@dataclass(frozen=True)
class RewriteResult:
    """Rewritten source and the names of the rewrites that fired."""

    source: str
    applied: tuple[str, ...]


def refactor_source(source: str, *, naive: bool = False) -> RewriteResult:
    """Apply every rewrite that matches. Returns the original on a parse error.

    Args:
        source: Python module source.
        naive: Skip the preconditions that make the accumulator rewrite safe.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return RewriteResult(source=source, applied=())

    rewriter = _Rewriter(naive=naive)
    rewriter.visit(tree)
    if not rewriter.applied:
        return RewriteResult(source=source, applied=())
    ast.fix_missing_locations(tree)
    return RewriteResult(source=ast.unparse(tree) + "\n", applied=tuple(rewriter.applied))


class _Rewriter(ast.NodeTransformer):
    """Walks every statement list and folds recognised loop shapes."""

    def __init__(self, *, naive: bool) -> None:
        self.naive = naive
        self.applied: list[str] = []

    def visit_Module(self, node: ast.Module) -> ast.Module:
        return self._visit_block(node)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
        return self._visit_block(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AsyncFunctionDef:
        return self._visit_block(node)

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.ClassDef:
        return self._visit_block(node)

    def visit_If(self, node: ast.If) -> ast.If:
        return self._visit_block(node)

    def visit_For(self, node: ast.For) -> ast.For:
        return self._visit_block(node)

    def visit_While(self, node: ast.While) -> ast.While:
        return self._visit_block(node)

    def _visit_block(self, node: _Block) -> _Block:
        self.generic_visit(node)
        for attribute in ("body", "orelse", "finalbody"):
            block = getattr(node, attribute, None)
            if isinstance(block, list):
                setattr(node, attribute, self._fold(block))
        return node

    def _fold(self, statements: list[ast.stmt]) -> list[ast.stmt]:
        """Collapse each `seed; for ...` pair in a statement list."""
        folded: list[ast.stmt] = []
        index = 0
        while index < len(statements):
            current = statements[index]
            following = statements[index + 1] if index + 1 < len(statements) else None
            replacement = (
                self._try_fold(current, following) if isinstance(following, ast.For) else None
            )
            if replacement is not None:
                folded.append(replacement)
                index += 2
                continue
            folded.append(current)
            index += 1
        return folded

    def _try_fold(self, seed: ast.stmt, loop: ast.For) -> ast.stmt | None:
        if not isinstance(seed, ast.Assign) or len(seed.targets) != 1:
            return None
        target = seed.targets[0]
        loop_target = loop.target
        if not isinstance(target, ast.Name) or not isinstance(loop_target, ast.Name):
            return None
        if loop.orelse:
            return None

        for builder in (self._fold_accumulator, self._fold_append, self._fold_extremum):
            replacement = builder(target, seed.value, loop, loop_target)
            if replacement is not None:
                return ast.Assign(
                    targets=[ast.Name(id=target.id, ctx=ast.Store())], value=replacement
                )
        return None

    def _fold_accumulator(
        self, name: ast.Name, seed_value: ast.expr, loop: ast.For, loop_target: ast.Name
    ) -> ast.expr | None:
        """`t = 0` + `for x in xs: t += EXPR`  ->  `t = sum(EXPR for x in xs)`.

        Two preconditions make this safe, and `naive` drops both: the seed must
        be literal zero, and the loop body must contain nothing but the
        accumulation. Without them the fold silently discards a starting value
        or a side effect.
        """
        if not self.naive and not _is_zero(seed_value):
            return None
        if self.naive:
            # Precondition skipped: any accumulation anywhere in the body is
            # folded, so sibling statements in that body are discarded.
            increment = next(
                (
                    found
                    for statement in loop.body
                    if (found := _accumulated_expr(statement, name.id)) is not None
                ),
                None,
            )
        else:
            increment = _accumulated_expr(_single(loop.body), name.id)
        if increment is None:
            return None
        self.applied.append("naive-sum" if self.naive else "sum-accumulator")
        if isinstance(increment, ast.Name) and increment.id == loop_target.id:
            return _call("sum", loop.iter)
        return _call("sum", _genexp(increment, loop))

    def _fold_append(
        self, name: ast.Name, seed_value: ast.expr, loop: ast.For, loop_target: ast.Name
    ) -> ast.expr | None:
        """`out = []` + an append loop  ->  a list comprehension."""
        del loop_target  # the append shapes are keyed on the accumulator, not the loop var
        if not (isinstance(seed_value, ast.List) and not seed_value.elts):
            return None
        statement = _single(loop.body)

        appended = _appended_expr(statement, name.id)
        if appended is not None:
            self.applied.append("append-to-comprehension")
            return _listcomp(appended, loop)

        if isinstance(statement, ast.If) and not _mentions(statement.test, name.id):
            then = _appended_expr(_single(statement.body), name.id)
            if then is None:
                return None
            if not statement.orelse:
                self.applied.append("filtered-append-to-comprehension")
                return _listcomp(then, loop, condition=statement.test)
            otherwise = _appended_expr(_single(statement.orelse), name.id)
            if otherwise is None:
                return None
            self.applied.append("branching-append-to-comprehension")
            ternary = ast.IfExp(test=statement.test, body=then, orelse=otherwise)
            return _listcomp(ternary, loop)
        return None

    def _fold_extremum(
        self, name: ast.Name, seed_value: ast.expr, loop: ast.For, loop_target: ast.Name
    ) -> ast.expr | None:
        """`m = xs[0]` + `for v in xs: if v > m: m = v`  ->  `m = max(xs)`."""
        if not (isinstance(seed_value, ast.Subscript) and _is_zero(seed_value.slice)):
            return None
        if ast.unparse(seed_value.value) != ast.unparse(loop.iter):
            return None
        statement = _single(loop.body)
        if not isinstance(statement, ast.If) or statement.orelse:
            return None
        test = statement.test
        if not (isinstance(test, ast.Compare) and len(test.ops) == 1):
            return None
        if not _is_named(test.left, loop_target.id):
            return None
        if not _is_named(test.comparators[0], name.id):
            return None
        assignment = _single(statement.body)
        if not isinstance(assignment, ast.Assign) or len(assignment.targets) != 1:
            return None
        if not _is_named(assignment.targets[0], name.id):
            return None
        if not _is_named(assignment.value, loop_target.id):
            return None

        builtin = {ast.Gt: "max", ast.Lt: "min"}.get(type(test.ops[0]))
        if builtin is None:
            return None
        self.applied.append(f"{builtin}-accumulator")
        return _call(builtin, loop.iter)


def _is_named(node: ast.expr, name: str) -> bool:
    """True when `node` is exactly the bare name `name`."""
    return isinstance(node, ast.Name) and node.id == name


def _single(block: list[ast.stmt]) -> ast.stmt | None:
    return block[0] if len(block) == 1 else None


def _is_zero(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value == 0 and not isinstance(node.value, bool)


def _mentions(node: ast.expr, name: str) -> bool:
    return any(isinstance(n, ast.Name) and n.id == name for n in ast.walk(node))


def _accumulated_expr(statement: ast.stmt | None, name: str) -> ast.expr | None:
    """Return EXPR from `name += EXPR` or `name = name + EXPR`."""
    if isinstance(statement, ast.AugAssign):
        target = statement.target
        if isinstance(target, ast.Name) and target.id == name and isinstance(statement.op, ast.Add):
            return statement.value if not _mentions(statement.value, name) else None
        return None
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        value = statement.value
        if not _is_named(statement.targets[0], name):
            return None
        if not (isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add)):
            return None
        if isinstance(value.left, ast.Name) and value.left.id == name:
            return value.right if not _mentions(value.right, name) else None
    return None


def _appended_expr(statement: ast.stmt | None, name: str) -> ast.expr | None:
    """Return EXPR from `name.append(EXPR)`."""
    if not isinstance(statement, ast.Expr):
        return None
    call = statement.value
    if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
        return None
    receiver = call.func.value
    if not (isinstance(receiver, ast.Name) and receiver.id == name):
        return None
    if call.func.attr != "append" or len(call.args) != 1 or call.keywords:
        return None
    return call.args[0] if not _mentions(call.args[0], name) else None


def _comprehension(loop: ast.For, condition: ast.expr | None = None) -> ast.comprehension:
    return ast.comprehension(
        target=loop.target, iter=loop.iter, ifs=[condition] if condition else [], is_async=0
    )


def _genexp(element: ast.expr, loop: ast.For) -> ast.GeneratorExp:
    return ast.GeneratorExp(elt=element, generators=[_comprehension(loop)])


def _listcomp(
    element: ast.expr, loop: ast.For, condition: ast.expr | None = None
) -> ast.ListComp:
    return ast.ListComp(elt=element, generators=[_comprehension(loop, condition)])


def _call(builtin: str, argument: ast.expr) -> ast.Call:
    return ast.Call(func=ast.Name(id=builtin, ctx=ast.Load()), args=[argument], keywords=[])
