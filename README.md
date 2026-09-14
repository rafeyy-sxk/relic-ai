# Relic

**An agent that refactors legacy Python on its own, and refuses to do it when it
cannot prove the change is safe.**

[![ci](https://github.com/rafeyy-sxk/relic-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/rafeyy-sxk/relic-ai/actions/workflows/ci.yml)
![python](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)
![mypy](https://img.shields.io/badge/mypy-strict-blue)
![coverage](https://img.shields.io/badge/coverage-95%25-brightgreen)
![license](https://img.shields.io/badge/license-MIT-green)

Point it at a repository and walk away. It ranks the files worth its attention,
writes a characterization test suite for each, **proves that suite can actually
detect a change**, refactors, verifies, and opens one branch per file. Anything
it cannot prove, it leaves alone and says why.

It also measures itself. Every model it can drive is scored over the same
corpus, and a model that stops earning its place is switched off automatically,
with the numbers written down next to the decision.

---

## The problem this is actually about

Refactoring legacy code needs tests, and legacy code has none. So you generate
them. Fine.

**But a generated test suite that passes proves nothing.** `assert True` passes
on the original, passes on the refactor, and protects nothing at all. A safety
net made of tests like that is indistinguishable from a real one on any report
you care to print, and it catches nothing.

That was the hole in the first version of this tool: it generated tests, ran
them, saw green, and went ahead.

So Relic attacks its own safety net before trusting it. It takes the original
file, plants a single small defect — a `>` becomes `<=`, a constant shifts by
one, a `+` becomes a `-` — and runs the generated suite against it. Then it does
that again, up to twelve times, each time at a different site.

A suite that notices is real. A suite that does not is decoration, and the file
is left untouched.

On the bundled demo module, measured just now:

```
$ relic refactor legacy_demo.py --provider mock --dry-run
  legacy_demo.py: applied (complexity 18 -> 14)
  safety net: 10/12 mutants killed (83%)
```

A suite of `assert True` on the same file kills **0 of 12**. Both pass on the
original. Only one of them is a safety net.

---

## Quickstart, 30 seconds, no API key

```bash
git clone https://github.com/rafeyy-sxk/relic-ai && cd relic-ai
python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/relic refactor legacy_demo.py --provider mock --dry-run
```

The `mock` provider is a deterministic offline engine: it builds
characterization tests by executing the module and recording what came back,
and refactors with AST rewrites. No key, no network, no variance. Everything
below works without one.

To use a real model, copy `.env.example` to `.env` and add a key.

---

## The pipeline

```
   repository
        │
        ▼
┌───────────────────────────────────────────────────────────┐
│ rank candidates          complexity · size · no tests     │  scanner.py
└───────────────────────────────────────────────────────────┘
        │  highest-scoring file
        ▼
┌───────────────────────────────────────────────────────────┐
│ generate characterization tests            ◄── the model  │  testgen
└───────────────────────────────────────────────────────────┘
        │
        ▼
   ╔═══════════════════════════════════════════════════════╗
   ║ GATE 1   do the tests pass on the ORIGINAL file?      ║  ──► skip
   ╚═══════════════════════════════════════════════════════╝
        │
        ▼
   ╔═══════════════════════════════════════════════════════╗
   ║ GATE 2   plant 12 defects. do the tests CATCH them?   ║  ──► skip
   ║          the suite has to be able to fail             ║
   ╚═══════════════════════════════════════════════════════╝
        │
        ▼
┌───────────────────────────────────────────────────────────┐
│ refactor                                   ◄── the model  │  refactor
└───────────────────────────────────────────────────────────┘
        │
        ▼
   ╔═══════════════════════════════════════════════════════╗
   ║ GATE 3   do the tests still pass on the REFACTOR?     ║  ──► skip
   ╚═══════════════════════════════════════════════════════╝
        │
        ▼
   ╔═══════════════════════════════════════════════════════╗
   ║ GATE 4   did complexity actually drop?                ║  ──► skip
   ╚═══════════════════════════════════════════════════════╝
        │
        ▼
   write file + tests, one branch per file, return to where you started
```

**Nothing in your working tree is touched until all four have passed.** Every
execution before that happens in a temporary sandbox on a copy. A file that
fails any gate is left byte for byte as it was, with no branch created and
nothing to clean up.

A skip is a good outcome. It is the tool declining to make a change it cannot
stand behind.

---

## Unattended mode

```bash
relic watch . --provider groq --max-files 5
```

Nobody chooses the files and nobody approves each step, so the guards do the job
an operator would:

| Guard | What it stops |
|---|---|
| Only scanner-ranked files, in rank order | Wandering into vendored code, migrations or tests |
| `--max-files` | An unbounded run, in both cost and blast radius |
| Refuses a repository with uncommitted changes, before starting | Its work being tangled up with yours |
| All four gates per file | A change that cannot be shown to be safe |
| One branch per file, returns to your branch | A 40-file diff nobody can review |
| `--dry-run` | Anything at all. Same verdicts, no writes |
| Ledger written after every file | Losing the reasoning when a run dies |

```bash
relic watch . --dry-run              # decide everything, write nothing
relic watch . --resume 20260914-1a2b # continue where a killed run stopped
```

Every run writes `.relic/runs/<run-id>.json`: what it considered, what it did,
what it refused, and the evidence for each — mutation score, complexity delta,
test output, token spend. It is rewritten atomically after every file, so a run
killed halfway leaves readable JSON rather than a truncated file, and `--resume`
picks up from what is already recorded instead of paying for it twice.

---

Here is a real run, on a three-file repository, start to finish:

```
$ relic watch . --provider mock --max-files 3
  reports.py: applied (complexity 9 -> 6, branch relic/reports-20260914-152437)
  shipping.py: applied (complexity 8 -> 7, branch relic/shipping-20260914-152439)
  pricing.py: applied (complexity 8 -> 5, branch relic/pricing-20260914-152440)

run 20260914-152436-8eac56  provider mock (deterministic-rewrites)
considered 3 files, acted on 3

    3  applied

  branches:
    relic/reports-20260914-152437
    relic/shipping-20260914-152439
    relic/pricing-20260914-152440

  tokens: 0 (offline provider)
  ledger: .relic/runs/20260914-152436-8eac56.json

$ git branch --list
* main
  relic/pricing-20260914-152440
  relic/reports-20260914-152437
  relic/shipping-20260914-152439

$ git status --short
?? .relic/
```

The only thing in `git status` is the run ledger. `main` is exactly where you
left it; the three refactors are on their own branches. (The ledger path is
printed in full by the tool and is shortened above.)

An excerpt of what landed on the `pricing` branch:

```diff
 def cheapest(prices):
     if not prices:
         return None
-    low = prices[0]
-    for p in prices:
-        if p < low:
-            low = p
+    low = min(prices)
     return low
```

And the ledger entry for `reports.py`, which is what makes the run
answerable afterwards:

```json
{
  "path": "reports.py",
  "outcome": "refactored",
  "detail": "complexity 9 -> 6",
  "provider": "mock",
  "model": "deterministic-rewrites",
  "lines_before": 28,
  "lines_after": 15,
  "complexity_before": 9,
  "complexity_after": 6,
  "tests_generated": 15,
  "safety_net_passed": true,
  "mutation": { "total": 10, "killed": 9, "score": 0.9, "survivors": ["constant: 0 -> 1"] },
  "verification_passed": true,
  "branch": "relic/reports-20260914-152437",
  "usage": { "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0 },
  "wall_time_s": 1.799
}
```

The surviving mutant is named, not hidden. Nine of ten planted defects were
caught; the tenth changed a constant in a branch the generated tests did not
reach. That is the kind of thing worth knowing about a safety net, and it is
recorded whether or not anyone looks.

---

## Choosing targets

`relic scan` ranks every eligible file and shows its reasoning:

```
$ relic scan . --limit 5
file              score  complexity  lines  tested
----------------  -----  ----------  -----  ------
rewrites.py       369.3         106    288     yes
characterize.py   236.7          61    267     yes
mutation.py       232.8          63    258     yes
openai_compat.py  201.6          54    231     yes
scorecard.py      194.9          50    284     yes
```

That is Relic ranking its own source, which is the honest way to show a
ranking: the files it puts at the top are the ones with the most branching, and
they are exactly the ones a reviewer of this repository should read first.

```
score = 3.0 × total cyclomatic complexity
      + 1.5 × worst single block
      + 0.1 × lines
      + 30  if nothing tests it yet
```

**Complexity dominates** because branching is what a refactor can actually
remove, and what a characterization test is most likely to notice a change in.
**The worst single block is weighted separately** so that one 20-branch function
outranks twenty trivial ones summing to the same total. **Untested files get a
flat bonus** because that is where a generated safety net adds cover that did
not exist.

Rejected with a stated reason: unparseable, no functions or classes, below the
complexity floor, or longer than `max_file_lines` — a file that does not fit in
a prompt comes back truncated. Test files, `setup.py`, `conftest.py` and package
boilerplate are never candidates. Ties break on path, so two runs over an
unchanged tree pick the same files in the same order.

---

## Measuring the models, and retiring the ones that do not earn it

This is the part that matters most, and it is the part that usually does not
exist. Picking a model is easy. Noticing six weeks later that it stopped being
the right one, and doing something about it, is not.

`relic eval` runs every provider over the same eight-module corpus
(`evals/corpus/`), through the real pipeline in dry-run mode, so it measures
exactly what a live run would do — including every gate that would have stopped
it — without writing anything.

Run on 2026-09-14 against a live Groq account, plus the offline baseline:

```
$ relic scorecard --breakdown

provider                     model  applied  success  net ok  mutation   cx  lines    time  tokens
----------  ----------------------  -------  -------  ------  --------  ---  -----  ------  ------
groq              qwen/qwen3.8-27b      6/8      75%     75%      100%  -18     +0  530.1s   21001
groq           openai/gpt-oss-120b      4/8      50%     62%       95%  -14   +156  113.2s   20925
mock        deterministic-rewrites      2/8      25%    100%       71%   -7    -28   13.3s       0
mock-naive          naive-rewrites      2/8      25%    100%       71%   -7    -28   13.5s       0
groq            openai/gpt-oss-20b      0/8       0%      0%        0%   +0     +0  155.3s   19785

success   share of corpus files that cleared all four gates
net ok    share whose generated tests passed on the original file
mutation  mean share of planted defects the generated tests caught
cx        total cyclomatic complexity change across applied files
tokens    0 means an offline provider, not a missing measurement

provider                     model  applied  net failed  vacuous  behaviour  no gain  error
----------  ----------------------  -------  ----------  -------  ---------  -------  -----
groq              qwen/qwen3.8-27b        6           1        0          0        0      1
groq           openai/gpt-oss-120b        4           3        0          1        0      0
mock        deterministic-rewrites        2           0        5          0        1      0
mock-naive          naive-rewrites        2           0        5          0        1      0
groq            openai/gpt-oss-20b        0           3        0          0        0      5
```

Every row came from a run that actually happened; `evals/results/` holds the
raw records, one per file, with the evidence behind each verdict.

**The bottom row is the whole argument.** `gpt-oss-20b` spent **19,785 tokens
and delivered nothing**. Not badly — nothing. It cost almost exactly what the
model above it cost and produced zero usable changes, because it could not
reliably emit a valid tool call:

```
400: Tool choice is required, but model did not call a tool
400: Failed to parse tool call arguments as JSON
413: Request too large for model `openai/gpt-oss-20b`
```

Without measurement that model looks like a cheap, sensible default. It is on
the same vendor, the same API and the same family as the model that scored 50%.
Nothing short of running it would have told you.

### What the columns say that no single one of them does

**`net ok` is how often a model's generated tests even passed on the unchanged
file.** The offline provider scores 100% for a structural reason: it *executes*
the module and writes down what came back, so its assertions cannot disagree
with reality. A hosted model *predicts* what the code will return, and it is
often wrong — not about the code, about arithmetic. Real failures from this run:

```
logstats.py   assert logstats.count_errors(lines) == 3
              E   AssertionError: assert 4 == 3

billing.py    assert billing.line_total([-1, 2], [3, 4]) == -11
              E   assert 5 == -11

textutil.py   assert textutil.word_lengths(input_text) == expected
              E   assert [12, 7, 5] == [12, 6, 5]
```

None of those is a misunderstanding of the code. The second one is
`-1 x 3 + 2 x 4`, which is 5, and the model wrote -11. The third is the length
of a word, off by one. **Every one of those tests would have gone into the
repository as the safety net.** Gate 1 caught all of them, which is exactly why
gate 1 runs before anything else touches the file. (All three are in
`evals/results/`, in the record for the model that produced them.)

**`mutation` is how strong the tests are when a model does get them right**, and
the ordering reverses: the hosted models' suites catch 95–100% of planted
defects against the offline generator's 71%, because they write tests about the
branches that matter instead of sampling arguments mechanically.

So: **the offline baseline is more reliable and less thorough; the hosted models
are more thorough and less reliable.** Neither column alone shows that, and no
amount of reading the output would have either.

### Caveats, because a number without one is worse than no number

- **A single eval run is a sample, not a verdict.** Three runs of
  `gpt-oss-120b` over this corpus scored 6/8, 3/8 and 4/8 on different days
  with the same prompts and `temperature=0.1`. The committed row is the last
  one. Run it again before betting anything on a gap this size — which costs
  one command, and is the point of having the harness.
- **`time` includes waiting on rate limits, not just model latency.** The Groq
  account used here allows 8,000 tokens a minute and a corpus pass needs about
  21,000, so most of `qwen`'s 530 seconds is Relic waiting where the server told
  it to.
- **`mock` and `mock-naive` score identically.** The corpus file that separates
  them — the one with an accumulator that starts from a stored balance rather
  than zero — is stopped at gate 2 for both, before the difference can show. The
  difference is real and is proven in `tests/test_pipeline.py` and
  `tests/test_rewrites.py`; it just does not reach the scorecard here.
- **`gpt-oss-20b`'s zero is the model, not the network.** Its failures were HTTP
  400 and 413 from the server. An earlier `qwen` run scored 0/8 on local DNS
  failures and was re-run rather than published, because a broken network is not
  a model result.

### Retirement happens without anyone remembering to do it

When a provider's success rate falls below `min_success_rate`, over at least
`min_samples` files, Relic disables it in `relic.toml` itself and writes down
why. On this corpus it retired its own offline baseline:

```toml
[providers.mock]
enabled = false
model = "deterministic-rewrites"

[[providers.mock.decisions]]
date = "2026-09-14"
action = "disabled"
metric = "success_rate"
value = 0.25
threshold = 0.6
samples = 8
reason = "best model deterministic-rewrites: 2 of 8 corpus files cleared every gate (25%), below the 60% threshold."
```

```
$ relic scorecard --why mock

mock is currently disabled.
  model: deterministic-rewrites

  Recorded decisions, newest last:
    2026-09-14  disabled  success_rate=0.25 threshold=0.6 samples=8
      best model deterministic-rewrites: 2 of 8 corpus files cleared every gate (25%), below the 60% threshold.

  To put it back: set enabled = true under [providers.mock].
  Relic re-enables it on its own if it clears the bar on a later eval.
```

**It reverses itself on the same evidence**, which that last line is promising.
Disabling only would be a ratchet: a model that improves, or one switched off
after a bad run, would stay off until a person happened to notice. A provider
Relic disabled is switched back on when a later eval clears the bar, with the
reversal appended in the same form. That path is covered by
`tests/test_scorecard.py::test_a_recovered_provider_is_switched_back_on`; it is
not shown here as a transcript because no committed eval result produces one,
and a transcript you cannot reproduce is worse than none.

Four rules keep the whole thing from being reckless:

1. **Relic only reverses its own decisions.** A provider with `enabled = false`
   and no decision record was switched off by a person, deliberately, and is
   never switched back on automatically.
2. **A provider is judged on its best model**, so one weak model does not retire
   a working adapter. `gpt-oss-20b` scoring zero does not take `groq` down with
   it, and that is why `groq` stays enabled at 75% on `qwen`.
3. **Nothing under `min_samples` is judged at all**, so a short run cannot
   retire a model on two files.
4. **Nothing is deleted and nothing is hidden.** The decision, its evidence and
   the line that reverses it are all in the file, and `relic.toml` says in its
   own header that Relic rewrites it and that comments are lost on that write.

Two more things worth knowing:

- **It retired its own default.** The offline provider is held to the same bar
  as everything else and does not clear it on this corpus. A tool that only ever
  retires other people's choices is not measuring anything.
- **Disabled means "not picked by default", not "unavailable".** `relic refactor
  --provider mock` still works, which is why the keyless quickstart above still
  works.

---

## Models

| Provider | What it is | Key | Adapter |
|---|---|---|---|
| **Open-weight via Groq** | `gpt-oss-120b`, `gpt-oss-20b`, `qwen3.8-27b`. The default, and what every measured number below came from | `GROQ_API_KEY` | `providers/groq.py` |
| **Claude (Anthropic)** | Messages API — its own auth header, schema key, response block type and usage fields | `ANTHROPIC_API_KEY` | `providers/anthropic.py` |
| **OpenAI** | chat completions | `OPENAI_API_KEY` | `providers/openai.py` |
| **Open-weight via Ollama** | the same class of model, local, no key, no egress | none | `providers/ollama.py` |
| **Offline** | deterministic, no key, no network — the baseline everything is scored against | none | `providers/mock.py` |

Four adapters plus the offline one, each unit-tested against faked HTTP so the
request asserted on is the one that would really be sent. **Every number in this
README came from a provider that actually ran**, and the scorecard names which
model produced it. The Claude, OpenAI and Ollama adapters ship and are tested;
they have not been scored here, and the scorecard shows only what was measured.

**Results come back as tool-call arguments, not prose.** Each task declares a
JSON schema and the model is required to call it (`tool_choice: required`). The
previous version asked for a fenced code block and split the reply on triple
backticks, which breaks the moment a model adds a preamble, nests a fence inside
a docstring, or returns two blocks. Now a reply that is not a valid tool call is
an error with a message that says what to do, instead of half a markdown fence
written to a source file.

Rate limits are handled by reading the server, not guessing: `Retry-After` and
the `x-ratelimit-reset-*` headers are honoured, in both plain seconds and the
`39.667s` / `25m55.199s` form, capped at one window.

### Adding a model is one file and one config line

```python
# src/relic/providers/together.py
from relic.config import ProviderConfig
from relic.providers import register
from relic.providers.base import Provider
from relic.providers.openai_compat import OpenAICompatibleProvider


@register("together")
def build_together(config: ProviderConfig) -> Provider:
    return OpenAICompatibleProvider(
        name="together",
        base_url=config.base_url or "https://api.together.xyz/v1",
        model=config.model or "some-model-id",
        api_key_env="TOGETHER_API_KEY",
    )
```

```toml
# relic.toml
[providers.together]
enabled = true
model = "some-model-id"
```

That is the whole change. The registry imports every module in the package on
first use, so there is no central list to keep in sync and no import to
remember. Then:

```bash
relic eval --provider together    # same corpus, same numbers, same table
```

A model with a different wire format needs a class instead of four lines —
`providers/anthropic.py` is that case, at 130 lines.

**Model ids go stale.** Every id in `.env.example` is a snapshot, and a vendor's
public documentation is not a promise about your account: the Groq docs list
`llama-3.3-70b-versatile`, and the account used for the numbers below could not
serve it. `relic providers` prints what Relic actually resolved, so that is
visible before a run rather than inside one:

```
$ relic providers
provider     state     status    model
  anthropic    disabled  no key   claude-sonnet-5
  groq         enabled   ready    openai/gpt-oss-120b
  mock         disabled  ready    deterministic-rewrites
  mock-naive   disabled  ready    naive-rewrites
  ollama       disabled  ready    qwen2.5-coder
  openai       disabled  no key   gpt-4o-mini
```

(`mock` reads `disabled` because the scorecard below retired it. `state` is
whether a run picks it by default; `status` is whether it could run at all.)

---

## Limits

Stated plainly, because the gates only mean something if the boundaries are
known.

- **Python only**, one file at a time. It will not restructure how modules fit
  together, and it does not follow imports.
- **The tests pin today's behaviour, bugs included.** That is the point — the
  job is to change the shape of the code without changing what it does — but it
  means the generated suite is a safety net, not a quality check. If the
  original returns `None` on an empty list, the tests will require that forever.
- **Mutation score is a sample, not a proof.** Twelve single-site defects across
  five operators is evidence that a suite can fail. It is not a guarantee that
  it catches every possible change, and the default 70% threshold is a judgement
  call, not a theorem.
- **The offline provider executes the target module** in a separate interpreter
  to observe its behaviour. Do not point it at code with import-time side
  effects.
- **The AST rewrites normalise formatting and drop comments**, because they go
  through `ast.unparse`. Hosted models return the file themselves and keep
  their own formatting.
- **High-branching files are often skipped**, because a generated suite around
  them rarely clears the mutation threshold. That is the guard working, and it
  means Relic is most useful on the middle of the distribution rather than the
  worst file in the repo.
- **Nothing is ever pushed or merged.** Relic opens branches and stops. It has
  no path into your default branch, on purpose.
- **Cost is unbounded per file but bounded per run.** `--max-files` is the only
  brake; there is no token budget.

---

## Development

```bash
make install     # venv + dev extras
make check       # ruff · ruff format --check · mypy --strict · pytest --cov (floor 80%)
make demo        # offline run on legacy_demo.py
make eval        # score every enabled provider
make scorecard   # print the table
```

CI runs the same checks on Python 3.11 and 3.12, plus an end-to-end run of the
packaged CLI from a clean install with every provider key blanked, which proves
the offline path really needs nothing.

```
src/relic/
  scanner.py       rank candidates, and say why            mutation.py    plant defects, check the suite catches them
  analysis.py      complexity, size, existing tests        sandbox.py     run generated code where it cannot do harm
  pipeline.py      the four gates                          apply.py       write the result, one branch per file
  watcher.py       unattended runs                         ledger.py      the resumable record
  evaluator.py     score a provider over the corpus        scorecard.py   compare, and retire the weak
  characterize.py  offline test synthesis                  rewrites.py    offline AST refactors
  providers/       one file per model                      prompts.py     task prompts and tool schemas
```

## See also

**[print-ready-agent](https://github.com/rafeyy-sxk)** — the same
build-an-agent-and-measure-it idea in **Go**, with a **TypeScript** client, a
**GraphQL** API, **Postgres** for state, deployed on **Cloud Run**. Relic is
Python and stays Python; that repo is the Go and TypeScript half.

## Docs

- **[docs/for-non-engineers.md](docs/for-non-engineers.md)** — the whole system
  with no code in it, for anyone who has to decide whether to let it near a
  codebase.
- **[SM-MAPPING.md](SM-MAPPING.md)** — which file answers which line of the role
  this was written for.
- **[CHANGELOG.md](CHANGELOG.md)** — what changed in the rebuild and why.

## Licence

MIT.

---

*Abdul Rafey, built with Claude Code as the development interface.*
