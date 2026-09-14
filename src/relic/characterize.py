"""Characterization tests, synthesised without a model.

A characterization test does not encode what code *should* do. It executes the
code as it stands, records what came back, and pins that down so any later edit
that changes it is visible. That is exactly the safety net a refactor needs, and
it can be built mechanically: pick arguments, run the function, write the answer
down as an assertion.

This is what the offline `mock` provider uses, and it is why Relic has a
provider that needs no key. Real models get the same job through a prompt.

The target module is imported and executed in a separate interpreter, so
anything with import-time side effects should not be pointed at this.
"""

from __future__ import annotations

import ast
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DEFAULT_TIMEOUT_SECONDS = 60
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


@dataclass(frozen=True)
class CallPlan:
    """One thing to try: optional setup, then an expression to evaluate."""

    label: str
    setup: str
    expression: str


@dataclass(frozen=True)
class Observation:
    """What actually happened when a plan ran."""

    label: str
    expression: str
    setup: str
    mode: str  # literal | approx | repr_match | raises | unusable
    value: str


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


def _parameters(node: ast.FunctionDef | ast.AsyncFunctionDef, *, skip_self: bool) -> list[str]:
    names = [arg.arg for arg in node.args.args]
    if skip_self and names and names[0] in ("self", "cls"):
        names = names[1:]
    return names


def _is_public(name: str) -> bool:
    return not name.startswith("_")


def plan_calls(source: str) -> list[CallPlan]:
    """Build a call plan for every public top-level function and class."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []

    sampler = ArgumentSampler(source)
    plans: list[CallPlan] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and _is_public(node.name):
            plans.extend(_plan_function(node, sampler))
        elif isinstance(node, ast.ClassDef) and _is_public(node.name):
            plans.extend(_plan_class(node, sampler))
    return plans


def _plan_function(
    node: ast.FunctionDef | ast.AsyncFunctionDef, sampler: ArgumentSampler
) -> list[CallPlan]:
    if isinstance(node, ast.AsyncFunctionDef):
        return []
    names = _parameters(node, skip_self=False)
    plans = []
    for variant in range(sampler.variants):
        arguments = ", ".join(sampler.for_parameter(name, variant) for name in names)
        plans.append(
            CallPlan(
                label=f"{node.name}_case{variant + 1}",
                setup="",
                expression=f"{node.name}({arguments})",
            )
        )
    return plans


def _plan_class(node: ast.ClassDef, sampler: ArgumentSampler) -> list[CallPlan]:
    """Construct the class, drive its public methods, then pin each result."""
    methods = [
        child
        for child in node.body
        if isinstance(child, ast.FunctionDef)
        and (_is_public(child.name) or child.name == "__init__")
    ]
    init = next((m for m in methods if m.name == "__init__"), None)
    init_args = ", ".join(
        sampler.for_parameter(name, 0)
        for name in (_parameters(init, skip_self=True) if init else [])
    )

    public = [m for m in methods if _is_public(m.name)]
    setup_lines = [f"subject = {node.name}({init_args})"]
    for variant in range(sampler.variants):
        for method in public:
            parameters = _parameters(method, skip_self=True)
            if parameters:
                call_args = ", ".join(sampler.for_parameter(name, variant) for name in parameters)
                setup_lines.append(f"subject.{method.name}({call_args})")
    setup = "\n".join(setup_lines)

    plans = []
    for variant in range(sampler.variants):
        for method in public:
            parameters = _parameters(method, skip_self=True)
            call_args = ", ".join(sampler.for_parameter(name, variant) for name in parameters)
            plans.append(
                CallPlan(
                    label=f"{node.name.lower()}_{method.name}_case{variant + 1}",
                    setup=setup,
                    expression=f"subject.{method.name}({call_args})",
                )
            )
    return plans


_DRIVER = """
import ast, importlib.util, json, sys

path, plans_json = sys.argv[1], sys.argv[2]
spec = importlib.util.spec_from_file_location("_relic_subject", path)
module = importlib.util.module_from_spec(spec)
sys.modules["_relic_subject"] = module
spec.loader.exec_module(module)

results = []
for plan in json.loads(plans_json):
    namespace = dict(vars(module))
    try:
        if plan["setup"]:
            exec(plan["setup"], namespace)
        value = eval(plan["expression"], namespace)
    except Exception as exc:
        results.append({**plan, "mode": "raises", "value": type(exc).__name__})
        continue
    if isinstance(value, float):
        results.append({**plan, "mode": "approx", "value": repr(value)})
        continue
    rendered = repr(value)
    try:
        ok = ast.literal_eval(rendered) == value
    except (ValueError, SyntaxError, TypeError):
        ok = False
    mode = "literal" if ok else "repr_match"
    results.append({**plan, "mode": mode, "value": rendered})

sys.stdout.write(json.dumps(results))
"""


def observe(
    module_path: Path, plans: list[CallPlan], timeout: int = DEFAULT_TIMEOUT_SECONDS
) -> list[Observation]:
    """Execute every plan against the module and record the outcome."""
    if not plans:
        return []
    payload = json.dumps(
        [{"label": p.label, "setup": p.setup, "expression": p.expression} for p in plans]
    )
    with tempfile.TemporaryDirectory(prefix="relic-observe-") as tmp:
        driver = Path(tmp) / "driver.py"
        driver.write_text(_DRIVER, encoding="utf-8")
        try:
            completed = subprocess.run(
                [sys.executable, str(driver), str(module_path), payload],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                cwd=module_path.parent,
            )
        except subprocess.TimeoutExpired:
            return []
    if completed.returncode != 0 or not completed.stdout.strip():
        return []
    try:
        records: list[dict[str, Any]] = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return []
    return [
        Observation(
            label=str(r["label"]),
            expression=str(r["expression"]),
            setup=str(r["setup"]),
            mode=str(r["mode"]),
            value=str(r["value"]),
        )
        for r in records
    ]


def render_tests(module_name: str, observations: list[Observation]) -> str:
    """Emit a pytest module pinning every observed result."""
    usable = [o for o in observations if o.mode != "unusable"]
    lines = [
        '"""Characterization tests generated by Relic.',
        "",
        "Each assertion records what the module did when these tests were written.",
        "They exist to make any behaviour change during a refactor visible, not to",
        "describe what the code ought to do.",
        '"""',
        "",
        "import pytest",
        "",
        f"from {module_name} import *  # noqa: F403",
        f"import {module_name} as subject_module  # noqa: F401",
        "",
    ]
    for observation in usable:
        lines.extend(["", ""])
        lines.append(f"def test_{observation.label}() -> None:")
        for setup_line in filter(None, observation.setup.splitlines()):
            lines.append(f"    {setup_line}")
        lines.extend(_render_assertion(observation))
    if not usable:
        lines.extend(["", "", "def test_module_imports() -> None:", "    assert subject_module"])
    return "\n".join(lines) + "\n"


def _render_assertion(observation: Observation) -> list[str]:
    expression = observation.expression
    if observation.mode == "raises":
        return [
            f"    with pytest.raises({observation.value}):",
            f"        {expression}",
        ]
    if observation.mode == "approx":
        return [f"    assert {expression} == pytest.approx({observation.value})"]
    if observation.mode == "repr_match":
        return [f"    assert repr({expression}) == {observation.value!r}"]
    if observation.value in ("None", "True", "False"):
        return [f"    assert {expression} is {observation.value}"]
    return [f"    assert {expression} == {observation.value}"]


def count_tests(test_source: str) -> int:
    """How many test functions a generated suite contains."""
    try:
        tree = ast.parse(test_source)
    except SyntaxError:
        return 0
    return sum(
        1
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    )
