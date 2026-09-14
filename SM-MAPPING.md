# Where this repo answers the Sticker Mule AI agent engineer posting

Their words on the left, verbatim. What answers them on the right, with the
file or command to look at. Every row points at something that exists in this
repository and runs, or says plainly that it does not. One row says that.

---

## Requirements

| Their line | Where it is answered |
|---|---|
| **"Experience building agents that run on their own and do meaningful work."** | `relic watch <repo>` — `src/relic/watcher.py`. Scans, ranks, picks its own targets and works through them with nobody in the loop. Guards stand in for the operator: `max_files` counted per run rather than per invocation, a refusal to start on uncommitted tracked changes or on a branch an interrupted run left behind, one branch per file with the checkout restored on failure too, never writing over a file it did not create, `--dry-run`, `--resume`. Every decision and its evidence goes to `.relic/runs/<run-id>.json` and `.relic/logs/<run-id>.jsonl` (`src/relic/ledger.py`, `src/relic/logging_setup.py`), the ledger rewritten atomically after each file so a killed run is readable and resumable. Tests: `tests/test_watcher.py`, `tests/test_apply.py`. |
| **"Strong with Grok, Claude, OpenAI, and open source."** | One `Provider` protocol, one file per model: `anthropic.py` (Claude, Messages API), `openai.py`, `ollama.py` (open weights locally, no key), `mock.py` (offline), and `groq.py` for open-weight `gpt-oss` and `qwen`. **Note the substitution: Grok is xAI's model, Groq is an inference provider, and there is no xAI adapter here** — the shape of one is the four lines in `openai.py`. Results arrive as forced tool-call arguments rather than parsed out of a markdown fence. Tests: `tests/providers/test_vendor_adapters.py` exercises every adapter against faked HTTP **at its real host**, asserting the URL, the auth header, the key environment variable and the payload fields that differ between vendors. The scorecard reports only models that were run. |
| **"Comfortable in Go, TypeScript, GraphQL, Postgres, GCP."** | **Not answered by this repository.** Relic is Python throughout and there is nothing here in Go, TypeScript, GraphQL, Postgres or GCP. Dressing it up as Go to tick the row would have been the wrong call; saying so is the alternative. Ask me about that stack directly. |
| **"Writes clearly in English."** | `README.md`, `docs/for-non-engineers.md` (the whole system explained with no code in it), `CHANGELOG.md`, and the commit messages, which say what changed and why rather than restating the diff. |

## What you'll do

| Their line | Where it is answered |
|---|---|
| **"Identify where agents can help and build them accordingly."** | `relic scan` — `src/relic/scanner.py`. Ranks files by total cyclomatic complexity, worst single block, size, and whether anything already tests them. `relic scan --why` prints the terms behind each score; `--log-level DEBUG` prints what was rejected and why. The weighting is in the module docstring and the README. Tests: `tests/test_scanner.py`. |
| **"Work with department leads to assess AI needs."** | `docs/for-non-engineers.md` is that conversation written down: what the agent does, what it refuses to do, how to read a scorecard, and the honest limits — in plain English, for someone who has to decide whether to let it near a codebase. |
| **"Help connect agents to appropriate third-party and internal tools."** | `src/relic/providers/base.py` defines the tool contract; `src/relic/prompts.py` declares the JSON schema each task returns through. The transport is real tool use: `tool_choice: required`, arguments validated against the schema, a prose reply treated as an error. `src/relic/providers/openai_compat.py` is the shared adapter; Anthropic's different shape gets its own. |
| **"Measure results and remove agents that don't deliver."** | `relic eval` and `relic scorecard` — `src/relic/evaluator.py`, `src/relic/scorecard.py`. Every provider runs the same eight-module corpus (`evals/corpus/`) and records tests generated, safety-net pass rate, **mutation score**, complexity and line deltas, wall time and tokens. A provider below `min_success_rate` over enough samples is **disabled in `relic.toml` automatically**, with the date, metric, value and threshold written next to it, and **a disabled provider is not what a run with no `--provider` picks** — which is the part that makes the decision mean anything. It is re-measured on later evals so it can earn its way back. `relic scorecard --why <name>` prints the record. Committed results: `evals/results/`. |
| **"Test new tools and models as they ship and adopt what works."** | Adding a model is **one file and one config line**. Drop a module in `src/relic/providers/` that calls `@register("name")` and add `[providers.name]` to `relic.toml`; the registry imports the package on first use, so there is no central list to edit (`src/relic/providers/__init__.py`). Then `relic eval --provider name` puts it on the same scorecard as everything else — and **adopt** is literal: when a provider's best measured model is not the one `relic.toml` names, and the configured one has its own record and scored lower, the scorecard replaces it and writes the comparison next to it. |
| **"Advise others on AI capabilities to help them perform."** | `docs/for-non-engineers.md`, and the design that made it writable: every skip carries a stated reason, every provider decision carries its evidence, and `relic scorecard --why` explains itself to whoever asks. |

---

## The two things worth reading first

**`src/relic/mutation.py`** — the argument this repository is actually making.
A generated test suite that passes on the original proves nothing; `assert True`
passes too. So before trusting a suite, Relic plants defects in the original
code and requires the suite to catch them. A suite that catches too few is
rejected and the file is left alone. Measured on the bundled demo module: a
synthesised characterization suite kills 9 of 12 planted defects, `assert True`
kills 0 of 12.

**`src/relic/pipeline.py`** — the four gates, and the fact that nothing in the
working tree is touched until all four have passed.
