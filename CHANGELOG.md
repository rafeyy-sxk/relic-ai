# Changelog

All notable changes to this project are documented here. This project follows
[Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [0.2.0] - 2026-09-14

A rebuild. The safety loop is the same idea; everything that decides whether it
is safe is new.

### Added

- **The mutation guard.** Before trusting a generated test suite, Relic plants
  single-site defects in the original module and requires the suite to catch
  them. A suite that passes on the original but notices nothing is rejected and
  the file is left alone. This is the check that makes the safety net mean
  something, and it did not exist before.
- **Unattended mode.** `relic watch <repo>` scans, ranks and works through a
  repository with no human in the loop, one branch per file, bounded by
  `max_files`, with `--dry-run` and `--resume`.
- **A resumable run ledger** at `.relic/runs/<run-id>.json`, rewritten
  atomically after every file, recording every verdict with the evidence behind
  it.
- **Target selection.** `relic scan` ranks files by cyclomatic complexity, the
  worst single block, size and whether any test covers them, and prints the
  reasons behind each score.
- **Provider evaluation.** `relic eval` runs every enabled provider over a
  fixed eight-module corpus and records tests generated, safety-net pass rate,
  mutation score, complexity and line deltas, wall time and token spend.
- **Automatic provider retirement.** A provider below `min_success_rate` over
  at least `min_samples` files is disabled in `relic.toml` with the date, the
  metric, its value and the threshold appended. `relic scorecard --why <name>`
  prints the record and the one line that reverses it.
- **Providers as one file each**, discovered automatically: Groq, Anthropic,
  OpenAI, Ollama, and two offline providers that need no key.
- **Tool-call transport.** Results arrive as the arguments of a forced tool
  call instead of being parsed out of a markdown fence.
- Rate-limit handling that honours `Retry-After` and the `x-ratelimit-reset-*`
  headers instead of guessing.
- `docs/for-non-engineers.md`, `SM-MAPPING.md`, a `Makefile`, and CI running
  ruff, `mypy --strict` and pytest with a coverage floor on Python 3.11 and
  3.12.

### Changed

- **The working tree is only touched after every gate has passed.** The
  previous design wrote the generated test into the source tree and overwrote
  the module before knowing whether either was any good, then tried to undo
  that on failure. Generated code now runs only in a temporary sandbox.
- Packaging installs as `relic` rather than `src.relic`.
- Dependencies are the four the code actually uses. The previous metadata
  declared `google-generativeai` while the code imported `google.genai` and
  `google.api_core`, so a clean install of the declared dependencies could not
  import the CLI; `python-dotenv`, `openai`, `requests` and `streamlit` were
  imported but never declared.
- Structured JSON logs are written to `.relic/logs/`, which the documentation
  previously described but nothing produced.
- `--dry-run` exists, which the documentation previously described but the CLI
  did not accept.
- Branch names are `relic/<file>-<timestamp>`, one per file.
- `--model` reaches every provider rather than only one of them.

### Removed

- The Streamlit UI, which was 507 lines depending on a package the project
  metadata did not declare.
- The Gemini adapter, which could not be imported from either declared
  dependency set.

## [0.1.0] - 2026-09

- Initial release: a CLI that generated tests for a legacy Python file,
  refactored it with an LLM, re-ran the tests and committed to a branch.
