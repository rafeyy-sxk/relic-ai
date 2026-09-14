"""Shared fixtures.

Every test runs offline. No test in this suite may reach a real provider: the
autouse fixture below strips provider keys from the environment so an
accidentally-unmocked call fails loudly instead of spending money.
"""

from __future__ import annotations

import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

PROVIDER_KEY_VARS = (
    "GROQ_API_KEY",
    "GROQ_BASE_URL",
    "GROQ_MODEL",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_MODEL",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_BASE_URL",
    "ANTHROPIC_MODEL",
    "OLLAMA_BASE_URL",
    "OLLAMA_MODEL",
)

LEGACY_SOURCE = textwrap.dedent(
    '''
    """A small messy module used across the tests."""


    def calculate_total(items, discount=0):
        result = 0
        for item in items:
            result = result + item
        if discount > 0:
            result = result - (result * discount / 100)
        return result


    def find_max(numbers):
        if not numbers:
            return None
        max_val = numbers[0]
        for n in numbers:
            if n > max_val:
                max_val = n
        return max_val
    '''
).lstrip()


@pytest.fixture(autouse=True)
def _no_provider_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    """Guarantee no test can accidentally authenticate against a real API."""
    for variable in PROVIDER_KEY_VARS:
        monkeypatch.delenv(variable, raising=False)


@pytest.fixture
def legacy_module(tmp_path: Path) -> Path:
    """A messy module on disk, ready to be scanned or refactored."""
    path = tmp_path / "legacy.py"
    path.write_text(LEGACY_SOURCE, encoding="utf-8")
    return path


@pytest.fixture
def legacy_source() -> str:
    return LEGACY_SOURCE


@pytest.fixture
def git_repo(tmp_path: Path) -> Iterator[Path]:
    """An initialised git repo with one commit, for the branch/commit paths."""
    import subprocess

    repo = tmp_path / "repo"
    repo.mkdir()
    run = lambda *args: subprocess.run(  # noqa: E731
        ["git", *args], cwd=repo, check=True, capture_output=True
    )
    run("init", "-b", "main")
    run("config", "user.email", "test@example.com")
    run("config", "user.name", "Test")
    (repo / "README.md").write_text("# fixture repo\n", encoding="utf-8")
    run("add", ".")
    run("commit", "-m", "initial")
    yield repo
