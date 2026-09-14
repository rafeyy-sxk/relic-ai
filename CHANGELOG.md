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
- **Automatic provider retirement, and it changes what a run does.** A
  provider below `min_success_rate` over at least `min_samples` files is
  disabled in `relic.toml` with the date, the metric, its value and the
  threshold appended, and **a disabled provider is not what a run with no
  `--provider` picks**. Naming it explicitly still works. It is re-measured on
  later evals so the automatic re-enable can fire without a person typing its
  name, and when a provider's best measured model is not the configured one
  and the configured one scored lower, the better model is adopted with the
  comparison written next to it. `relic scorecard --why <name>` prints the
  record.
- **Providers as one file each**, discovered automatically: Groq, Anthropic,
  OpenAI, Ollama, and two offline providers that need no key. Each is tested
  against faked HTTP at the host it would really call, asserting the URL, the
  auth header and the key environment variable, so a typo in any of them fails
  a test rather than shipping.
- **A shared HTTP transport** (`providers/http.py`) carrying the retries, the
  `Retry-After` and `x-ratelimit-reset-*` handling and the error descriptions
  for every hosted adapter, rather than for one of them.
- **`relic scan --why`**, which prints the terms behind each score, and
  `--log-level DEBUG`, which prints what was rejected and why. Both were
  computed and shown nowhere.
- **Tool-call transport.** Results arrive as the arguments of a forced tool
  call instead of being parsed out of a markdown fence.
- Rate-limit handling that honours `Retry-After` and the `x-ratelimit-reset-*`
  headers instead of guessing.
- `docs/for-non-engineers.md`, `SM-MAPPING.md`, a `Makefile`, and CI running
  ruff, `ruff format --check`, `mypy --strict` over the source **and the
  tests**, and pytest with a coverage floor on Python 3.11 and 3.12 — plus two
  end-to-end runs of the packaged CLI with every provider key blanked, one of
  which actually branches and commits.
- `make demo-watch`, an unattended run on a throwaway repository built from
  files that ship here, so the README's `relic watch` transcript is
  reproducible from a clean clone.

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
- Structured JSON logs are written to `.relic/logs/` by every `relic watch`
  run, which the documentation previously described but nothing produced. The
  run id reached the logger as None on a fresh run, so the file only ever
  appeared on the `--resume` path.
- **Generated tests run with no provider keys in their environment.** They used
  to inherit the whole parent environment, including the API key `relic` had
  just loaded from `.env`, in a temp directory with no other restriction. The
  child now gets an allowlisted environment with `HOME` and `TMPDIR` inside the
  throwaway directory, in its own process group, killed as a group on timeout
  and on teardown. The documentation now states what that is and what it is
  not; it is not a security boundary.
- **The write path restores the checkout on every failure.** A pre-commit hook
  rejecting the write used to leave the operator on a `relic/...` branch with a
  staged diff while `relic` exited zero. A run with any errored file now exits
  1.
- **An existing test file is never overwritten.** The generated suite went to
  `test_<stem>.py` unconditionally; for an uncommitted hand-written file of
  that name the content existed in no commit afterwards.
- **`--max-files` caps the run, not the invocation.** Three resumes of a
  `--max-files 2` run acted on six files and opened six branches. A file that
  errored is retried on resume instead of being skipped forever.
- **A capped mutation run samples the whole file.** It took each operator's
  first few sites, which is the top of the file: on this repository's own
  highest-ranked file 3 of 13 top-level symbols ever received a planted defect,
  against 7 now. A mutant whose run times out is no longer counted as a kill,
  and a "mutant" that unparses byte-identically to the original is dropped
  rather than reported as an uncaught defect.
- **The generated suite can be collected where it is committed.** It emitted
  `from <stem> import *`, which does not resolve inside a package, so the
  safety net Relic committed next to a module was a collection error.
- **`relic.toml` survives a machine write.** Keys this version does not model —
  a `[notifications]` table, a `run.concurrency`, a per-provider `api_key_env` —
  were silently dropped on any eval that produced a decision. Both `relic.toml`
  and `.env` are also searched for upwards, so a nested file no longer runs on
  defaults while the operator's settings sit unread at the repository root.
- **Claude takes no sampling parameters.** The adapter sent `temperature`,
  which its own default model rejects with an HTTP 400, so it could not
  complete a single call. Ollama is sent `max_tokens` rather than
  `max_completion_tokens` and no `tool_choice`, neither of which its API
  accepts.
- pytest is a runtime dependency. The pipeline shells out to it for every gate,
  so an install without it reported each file as a false "tests failed on the
  original".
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
