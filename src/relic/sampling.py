"""Choosing arguments to call legacy code with.

Two things decide a sample. **Parameter names decide the shape**, because names
are the only type information legacy code reliably carries. **The module's own
comparison constants decide the values**, so the samples land on both sides of
the branches it actually has.

The second part matters more than it sounds. Fixed values never cross a
threshold the code cares about: a module branching on `hours > 40` is not
exercised by 3 and 7, so a generated suite would pin one side of the branch and
the mutation guard would correctly report it as weak. Reading the constants out
of the source is ordinary boundary-value analysis, and it is what makes the
offline generator a fair baseline rather than a straw man.
"""

from __future__ import annotations

import ast

__all__ = ["VARIANTS_PER_SYMBOL", "ArgumentSampler", "boundaries"]

VARIANTS_PER_SYMBOL = 5
MAX_BOUNDARIES = 4

_SEQUENCE_HINTS = (
    "items",
    "data",
    "values",
    "numbers",
    "nums",
    "prices",
    "scores",
    "rows",
    "lines",
    "entries",
    "seq",
    "records",
    "readings",
    "temps",
    "list",
    "args",
)
_TEXT_HINTS = (
    "text",
    "name",
    "label",
    "word",
    "string",
    "message",
    "msg",
    "title",
    "key",
    "code",
    "line",
    "path",
    "prefix",
    "suffix",
)
_BOOL_HINTS = ("flag", "enable", "active", "verbose", "debug", "strict", "reverse")
_MAPPING_HINTS = ("map", "mapping", "lookup", "config", "options", "table", "counts")

# Plural time units are nearly always a scalar quantity rather than a
# collection, so they are checked before the "ends in s means a sequence" rule.
_SCALAR_NAMES = frozenset(
    {"hours", "days", "minutes", "seconds", "years", "months", "weeks", "units"}
)

# Variant 4 carries a separator on purpose: splitting on a delimiter that is
# sometimes absent is one of the commonest branches in this kind of code.
_TEXTS = ("sample text", "Other Value", "", "ERROR: disk full", "single")
_BOOLS = (True, False, True, False, True)
_MAPPINGS: tuple[dict[str, int], ...] = ({"a": 1, "b": 2}, {"a": 5}, {}, {"a": 0}, {"x": 9})


def boundaries(source: str) -> list[int | float]:
    """Numeric constants the module compares against.

    Fixed sample values never cross a threshold the code cares about. A module
    that branches on `hours > 40` is not exercised by 3 and 7, so the pinned
    behaviour would cover one side of the branch and the mutation guard would
    correctly report the suite as weak. Reading the comparison constants out of
    the source and sampling either side of them is ordinary boundary-value
    analysis, and it is what makes the offline generator a fair baseline rather
    than a straw man.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    found: list[int | float] = []
    constants = {
        node.targets[0].id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Constant)
        and isinstance(node.value.value, int | float)
        and not isinstance(node.value.value, bool)
    }
    for node in ast.walk(tree):
        if not isinstance(node, ast.Compare):
            continue
        for operand in (node.left, *node.comparators):
            value = _numeric_value(operand, constants)
            if value is not None and value not in found:
                found.append(value)
    return found[:MAX_BOUNDARIES]


def _numeric_value(node: ast.expr, constants: dict[str, int | float]) -> int | float | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, int | float):
        return None if isinstance(node.value, bool) else node.value
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    return None


class ArgumentSampler:
    """Chooses literal arguments for a module's functions.

    Parameter names are the only type information legacy code reliably carries,
    so they decide the shape. The module's own comparison constants decide the
    values, so the samples land on both sides of the branches it actually has.
    """

    def __init__(self, source: str = "") -> None:
        self.boundaries = boundaries(source)

    @property
    def variants(self) -> int:
        return VARIANTS_PER_SYMBOL

    def _edges(self) -> tuple[int | float, int | float]:
        """Two values to sample around: the module's own, or a plain default.

        With a single boundary both edges are that value, so the samples land
        one below and one above it rather than straddling an unrelated default.
        """
        if not self.boundaries:
            return 1, 2
        if len(self.boundaries) == 1:
            return self.boundaries[0], self.boundaries[0]
        return self.boundaries[0], self.boundaries[1]

    def _numbers(self) -> list[int | float]:
        low, high = self._edges()
        return [3, 7, 0, low - 1, high + 1]

    def _sequences(self) -> list[list[int | float]]:
        low, high = self._edges()
        return [[1, 2, 3, 4], [10, -3, 7], [], [low - 1, low, low + 1], [high + 1, high - 1]]

    def for_parameter(self, parameter: str, variant: int) -> str:
        """A literal argument for `parameter`, for the given variant index."""
        index = variant % VARIANTS_PER_SYMBOL
        lowered = parameter.lower()
        if lowered in _SCALAR_NAMES:
            return repr(self._numbers()[index])
        if any(hint in lowered for hint in _MAPPING_HINTS):
            return repr(_MAPPINGS[index])
        if any(hint in lowered for hint in _SEQUENCE_HINTS) or lowered.endswith("s"):
            return repr(self._sequences()[index])
        if any(hint in lowered for hint in _TEXT_HINTS):
            return repr(_TEXTS[index])
        if any(hint in lowered for hint in _BOOL_HINTS):
            return repr(_BOOLS[index])
        return repr(self._numbers()[index])
