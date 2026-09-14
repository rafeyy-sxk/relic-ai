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

from relic.sampling import ArgumentSampler

DEFAULT_TIMEOUT_SECONDS = 60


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
        "import importlib.util",
        "import pathlib",
        "import sys",
        "",
        "import pytest",
        "",
        # The suite is committed next to the module it covers, which inside a
        # package means `from <stem> import *` does not resolve: the file is
        # `myapp.test_pricing` and there is no top-level `pricing`. Loading the
        # sibling by path works in a package, in a flat layout and in the
        # sandbox, which are the three places this file has to run.
        "_spec = importlib.util.spec_from_file_location(",
        f'    "{module_name}", pathlib.Path(__file__).with_name("{module_name}.py")',
        ")",
        "assert _spec is not None and _spec.loader is not None",
        "subject_module = importlib.util.module_from_spec(_spec)",
        f'sys.modules["{module_name}"] = subject_module',
        "_spec.loader.exec_module(subject_module)",
        "globals().update(",
        '    {k: v for k, v in vars(subject_module).items() if not k.startswith("_")}',
        ")",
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
