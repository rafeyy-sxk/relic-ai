"""Prompts and the tool schemas that carry results back.

Both tasks return their result as the arguments of a forced tool call. That is
what makes a reply either usable or an explicit error, with no middle ground
where half a markdown fence gets written to a source file.
"""

from __future__ import annotations

from relic.providers.base import CompletionRequest, Task, Tool

MAX_SOURCE_CHARS = 24_000

# Only `code` is required, in both schemas, because only `code` is load-bearing.
# Two live failures taught this. A `test_count` field the pipeline never used
# was rejected as "expected integer, but got null" when a small model sent null
# for it. A required `summary` was rejected as "missing properties: 'summary'"
# when a model returned perfectly good code without one. Both cost the whole
# file. Every non-essential field in a tool schema is one more way for a model
# to fail on something that did not matter.
TESTGEN_TOOL = Tool(
    name="submit_tests",
    description="Submit a complete pytest module that pins the current behaviour of the source.",
    parameters={
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "The complete pytest module source, ready to write to a file.",
            },
        },
        "required": ["code"],
    },
)

REFACTOR_TOOL = Tool(
    name="submit_refactor",
    description="Submit the complete refactored module source.",
    parameters={
        "type": "object",
        "properties": {
            "code": {
                "type": "string",
                "description": "The complete refactored module source, ready to write to a file.",
            },
            "summary": {
                "type": "string",
                "description": "One or two sentences on what changed and why.",
            },
        },
        "required": ["code"],
    },
)

TESTGEN_SYSTEM = """\
You write characterization tests for legacy Python.

A characterization test records what the code does today so that any later \
change to that behaviour becomes visible. It is not a specification and it is \
not a bug report.

Rules:
- Pin the CURRENT behaviour, including behaviour that looks wrong. Never write \
a test that asserts what the code should have done.
- If a call raises today, assert that it still raises, with pytest.raises.
- Cover every public function and class, including empty and boundary inputs.
- Import the module under test by the module name you are given.
- Use pytest.approx for floating point results.
- The module must run with no fixtures beyond pytest itself, no network, no \
filesystem writes and no mocking.
- Return the complete module through the submit_tests tool. Never return prose.\
"""

REFACTOR_SYSTEM = """\
You refactor legacy Python without changing what it does.

Rules:
- Behaviour is fixed. Same return values, same exceptions, same side effects, \
same ordering, for every input including empty and boundary ones.
- Reduce branching: fold accumulation loops into sum, max, min or a \
comprehension where that is exactly equivalent.
- Add type hints, add docstrings where they are missing, follow PEP 8.
- Keep every public name exactly as it is. Do not add, remove or rename \
anything importable.
- Add no imports beyond the standard library, and none that are unused.
- Return the complete module through the submit_refactor tool. Never return a \
diff, a fragment or prose.\
"""


def build_request(
    task: Task,
    source: str,
    module_name: str,
    *,
    temperature: float = 0.1,
    max_tokens: int = 8000,
) -> CompletionRequest:
    """Assemble the request for one task against one module's source."""
    if task == "testgen":
        system, tool = TESTGEN_SYSTEM, TESTGEN_TOOL
        instruction = (
            f"Write a pytest module named test_{module_name}.py that pins the current "
            f"behaviour of the module `{module_name}` below."
        )
    else:
        system, tool = REFACTOR_SYSTEM, REFACTOR_TOOL
        instruction = (
            f"Refactor the module `{module_name}` below. Its current behaviour is "
            f"covered by characterization tests that must still pass unchanged."
        )

    truncated = source[:MAX_SOURCE_CHARS]
    user = f"{instruction}\n\n```python\n{truncated}\n```"
    return CompletionRequest(
        task=task,
        system=system,
        user=user,
        tool=tool,
        source=source,
        module_name=module_name,
        temperature=temperature,
        max_tokens=max_tokens,
    )
