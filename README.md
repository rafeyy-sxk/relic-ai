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
  safety net: 9/12 mutants killed (75%)
```

A suite of `assert True` on the same file kills **0 of 12**. Both pass on the
original. Only one of them is a safety net.

---

## Quickstart, 30 seconds, no API key

```bash
git clone https://github.com/rafeyy-sxk/relic-ai && cd relic-ai
python3.12 -m venv .venv && .venv/bin/pip install -e ".[dev]"
.venv/bin/relic refactor legacy_demo.py --provider mock --dry-run
```

3.11 works too. The version is named on purpose: `python3` on a stock macOS is
3.9, and its pip fails with "File setup.py or setup.cfg not found", which sends
you looking at packaging instead of at your interpreter.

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
   ║ GATE 2   plant up to 12 defects. do they get CAUGHT?  ║  ──► skip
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
execution before that happens on a copy, in a throwaway directory outside your
repository. A file that fails any gate is left byte for byte as it was, with no
branch created and nothing to clean up.

**What that directory is, precisely, because it is the first thing worth
checking.** A fresh `tempfile.mkdtemp()`, run in its own process group, under an
environment built from an allowlist rather than inherited — no `GROQ_API_KEY`,
no `ANTHROPIC_API_KEY`, nothing else you have exported — with `HOME` and
`TMPDIR` pointed inside it and a timeout that kills the whole group.
**It is not a security boundary.** The suite runs as you, on your machine; it
can still open a socket and still write to an absolute path it names. So: a bad
generation cannot dirty your tree, read your keys or outlive the run, and a
deliberately hostile one is only as contained as any program you chose to run.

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
| `--max-files`, counted per run id and not per invocation | An unbounded run, in both cost and blast radius. Three resumes cannot spend the budget three times |
| Refuses uncommitted tracked changes before starting | Its work being tangled up with yours |
| Refuses to start on a branch an interrupted run left behind | Stacking this run's branches on somebody's orphan |
| All four gates per file | A change that cannot be shown to be safe |
| One branch per file, and the checkout is restored on failure too | A 40-file diff nobody can review, and being stranded on a relic branch when a commit hook says no |
| Never writes over a file it did not create | Destroying a hand-written `test_foo.py`, which for an uncommitted one is permanent |
| `--dry-run` | Any write. Same verdicts, same evidence |
| Ledger written after every file | Losing the reasoning when a run dies |
| Exit code 1 if any file errored | A cron job reading a failed run as a success |

```bash
relic watch . --dry-run              # decide everything, write nothing
relic watch . --resume 20260914-1a2b # continue where a killed run stopped
```

Every run writes `.relic/runs/<run-id>.json` and `.relic/logs/<run-id>.jsonl`:
what it considered, what it did, what it refused, and the evidence for each. The
ledger is rewritten atomically after every file, so a run killed halfway leaves
readable JSON rather than a truncated file, and `--resume` picks up from what is
already recorded instead of paying for it twice.

**`--max-files` belongs to the run, not to the command.** Resuming a run capped
at 5 does not grant it another 5; raising the flag on the resume is how you go
further. A file that **errored** is the one exception to "already recorded": it
is tried again, because a commit hook or a dropped connection is not a verdict,
and skipping it forever while reporting a clean run is how a transient failure
becomes permanent.

---

Here is a real run, start to finish. `make demo-watch` builds the repository it
runs on out of three files that ship in this one, so this whole block is
reproducible from a clean clone with no key:

```
$ make demo-watch
  readings.py: applied (complexity 17 -> 12, branch relic/readings-20260914-181538)
  textutil.py: skipped, no complexity gain - complexity did not drop (13 -> 13); nothing worth a branch
  billing.py: applied (complexity 11 -> 9, branch relic/billing-20260914-181541)

run 20260914-181536-245a3c  provider mock (deterministic-rewrites)
considered 3 files, acted on 3

    2  applied
    1  skipped, no complexity gain

  branches:
    relic/readings-20260914-181538
    relic/billing-20260914-181541

  tokens: 0 (offline provider)
  ledger: /private/tmp/relic-demo-repo/.relic/runs/20260914-181536-245a3c.json

$ git branch --list
* main
  relic/billing-20260914-181541
  relic/readings-20260914-181538
$ git status --short
?? .relic/
```

Two applied, one refused. (The run id and the timestamps in the branch names
are per-run; everything else reproduces.) `main` is exactly where you left it,
the two changes are on branches of their own, and the only thing in
`git status` is the run record. The third file is the point of the whole design: its safety net was
fine — it caught 6 of 6 planted defects — and the refactor still did not lower
complexity, so there was nothing worth a branch and Relic said so.

What landed on the `readings` branch:

```diff
 def coldest(readings):
     if not readings:
         return None
-    lowest = readings[0]
-    for r in readings:
-        if r < lowest:
-            lowest = r
+    lowest = min(readings)
     return lowest
```

And its ledger entry, which is what makes the run answerable afterwards —
copied out of the file the run above wrote, unedited:

```json
{
  "path": "/private/tmp/relic-demo-repo/readings.py",
  "outcome": "refactored",
  "detail": "complexity 17 -> 12",
  "provider": "mock",
  "model": "deterministic-rewrites",
  "lines_before": 45,
  "lines_after": 27,
  "complexity_before": 17,
  "complexity_after": 12,
  "tests_generated": 25,
  "safety_net_passed": true,
  "mutation": {
    "total": 12,
    "killed": 11,
    "score": 0.9167,
    "survivors": ["constant: 0 -> 1"],
    "timed_out": 0
  },
  "verification_passed": true,
  "branch": "relic/readings-20260914-181538",
  "usage": { "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0 },
  "wall_time_s": 2.189,
  "evidence": {},
  "attempts": 1
}
```

The surviving mutant is named, not hidden. Eleven of twelve planted defects
were caught; the twelfth changed a constant in a branch the generated tests did
not reach. `timed_out` is how many mutants hung rather than being judged, and
those are left out of the score entirely — a mutant the suite never evaluated is
not a mutant it killed. `attempts` is how many times this run has taken the file
through the pipeline: only an error is ever retried, and only once.

---

## Choosing targets

`relic scan` ranks every eligible file and shows its reasoning:

```
$ relic scan . --limit 5
file             score  complexity  worst block  lines  tested
---------------  -----  ----------  -----------  -----  ------
rewrites.py      369.3         106           15    288     yes
scorecard.py     262.2          69           11    387     yes
mutation.py      244.3          65           12    313     yes
characterize.py  238.4          61           18    284     yes
config.py        223.0          59           10    310     yes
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

**Complexity dominates** because branching is what a refactor can remove and
what a characterization test is most likely to notice a change in. **The worst
single block is weighted separately** so one 20-branch function outranks twenty
trivial ones summing to the same total. **Untested files get a flat bonus**
because that is where a generated safety net adds cover that did not exist.

`relic scan --why` prints the terms behind each score, and
`--log-level DEBUG` prints what was rejected and why:

```
$ relic scan . --limit 1 --why
file         score  complexity  worst block  lines  tested
-----------  -----  ----------  -----------  -----  ------
rewrites.py  369.3         106           15    288     yes

rewrites.py
    complexity 106
    worst block 15
    288 lines
    already tested
```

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

Run on 2026-09-14 against a live Groq account, plus the offline baseline. Every
row below is from `evals/results/`, which is committed:

```
$ relic scorecard --breakdown

provider                     model  applied  success  net ok  mutation   cx  lines    time  tokens
----------  ----------------------  -------  -------  ------  --------  ---  -----  ------  ------
groq           openai/gpt-oss-120b      6/8      75%     88%       94%  -23   +204  132.7s   24793
groq              qwen/qwen3.8-27b      3/8      38%     38%      100%   -7    -18  441.9s   14930
mock        deterministic-rewrites      2/8      25%    100%       69%   -7    -28   13.9s       0
mock-naive          naive-rewrites      2/8      25%    100%       69%   -7    -28   13.9s       0
groq            openai/gpt-oss-20b      1/8      12%     12%      100%   -1    +60  136.3s   22466

success   share of corpus files that cleared all four gates
net ok    share whose generated tests passed on the original file
mutation  mean share of planted defects the generated tests caught
cx        total cyclomatic complexity change across applied files
tokens    0 means an offline provider, not a missing measurement

provider                     model  applied  net failed  vacuous  behaviour  no gain  error
----------  ----------------------  -------  ----------  -------  ---------  -------  -----
groq           openai/gpt-oss-120b        6           1        0          1        0      0
groq              qwen/qwen3.8-27b        3           1        0          0        0      4
mock        deterministic-rewrites        2           0        5          0        1      0
mock-naive          naive-rewrites        2           0        5          0        1      0
groq            openai/gpt-oss-20b        1           2        0          0        0      5
```

**The bottom row is the argument.** `gpt-oss-20b` spent **22,466 tokens and
delivered one file out of eight**. It cost within 10% of the model at the top
and produced a fourteenth of the result, because it could not reliably emit a
valid tool call:

```
400: Failed to parse tool call arguments as JSON     (3 files)
400: Tool choice is required, but model did not call a tool
413: Request too large for model `openai/gpt-oss-20b`
```

Without measurement that model looks like a cheap, sensible default. Same
vendor, same API, same family as the model that scored 75%. Nothing short of
running it would have told you.

### What the columns say that no single one of them does

**`net ok` is how often a model's generated tests even passed on the unchanged
file.** The offline provider scores 100% for a structural reason: it *executes*
the module and writes down what came back, so its assertions cannot disagree
with reality. A hosted model *predicts* what the code will return, and it is
often wrong — not about the code, about arithmetic. Two real gate-1 failures
from this run, copied out of `evals/results/`:

```
logstats.py   assert logstats.count_errors(lines) == 3
  (120b)      E   AssertionError: assert 4 == 3

billing.py    assert billing.invoice_total([1.99], [3], 10, 7.5) == pytest.approx(5.55335)
  (qwen)      E   assert 5.775974999999999 == 5.55335 ± 5.6e-06
```

Neither is a misunderstanding of the code. They are arithmetic. **Both of those
suites would have gone into the repository as the safety net.** Gate 1 caught
them, which is exactly why gate 1 runs before anything else touches the file.

**`mutation` is how strong the tests are when a model does get them right**, and
the ordering reverses: the hosted suites catch 94–100% of planted defects
against the offline generator's 69%, because they write tests about the branches
that matter instead of sampling arguments mechanically. **The offline baseline
is more reliable and less thorough; the hosted models are more thorough and less
reliable**, and neither column alone shows that.

Nor is any one of them a verdict: `qwen` has the best mutation score on the
board, 100%, and applied three files out of eight. The breakdown table is what
tells you why.

### Caveats, because a number without one is worse than no number

- **A single eval run is a sample, not a verdict.** `qwen/qwen3.8-27b` scored
  6/8 on an earlier run of this same corpus and 3/8 here. `gpt-oss-120b` has
  scored 6/8, 4/8 and 3/8 on different days with the same prompts. Run it again
  before betting anything on a gap this size — which costs one command, and is
  the point of having the harness.
- **`qwen`'s four errors are the account, not the model.** All four are
  `429: Request too large`, which on this free tier means one request exceeded
  the tokens-per-minute allowance outright; a retry cannot fix that and Relic
  does not pretend it can. The 38% is a measurement of this model *on this
  account*, and the honest reading of it is "not comparable to the row above
  until it is re-run somewhere with a bigger allowance".
- **`time` includes waiting on rate limits, not just model latency.** This
  account allows 8,000 tokens a minute and a corpus pass needs about 25,000,
  so most of `qwen`'s 442 seconds is Relic waiting exactly as long as the
  server told it to.
- **`mock` and `mock-naive` score identically.** The corpus file that separates
  them — the one with an accumulator that starts from a stored balance rather
  than zero — is stopped at gate 2 for both, before the difference can show. The
  difference is real and is proven in `tests/test_pipeline.py` and
  `tests/test_rewrites.py`; it just does not reach the scorecard here.

### Retirement happens without anyone remembering to do it

When a provider's success rate falls below `min_success_rate`, over at least
`min_samples` files, Relic disables it in `relic.toml` itself and writes down
why. Then, when a later eval clears the bar, it puts it back. **Both halves
happened during the run above, on real data**, because the weakest model was
measured first — `gpt-oss-20b` retired `groq`, and `gpt-oss-120b` brought it
back two commands later:

```
$ relic scorecard --why groq

groq is currently enabled.
  model: openai/gpt-oss-120b

  Recorded decisions, newest last:
    2026-09-14  disabled  success_rate=0.125 threshold=0.6 samples=8
      best model openai/gpt-oss-20b: 1 of 8 corpus files cleared every gate (12%), below the 60% threshold.
    2026-09-14  re-enabled  success_rate=0.75 threshold=0.6 samples=8
      best model openai/gpt-oss-120b: 6 of 8 corpus files cleared every gate (75%), at or above the 60% threshold.

  To switch it off by hand: set enabled = false under [providers.groq].
```

It also retired its own offline baseline, the one that costs nothing and is
therefore the easiest to leave in place out of politeness:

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

**Disabled means a run stops choosing it.** That is the part that is usually
missing, and it is the part worth checking first:

```
$ relic providers
provider       state  configured                   model
----------  --------  ----------  ----------------------
anthropic   disabled      no key         claude-sonnet-5
groq         enabled         yes     openai/gpt-oss-120b
mock        disabled         yes  deterministic-rewrites
mock-naive  disabled         yes          naive-rewrites
ollama      disabled         yes           qwen2.5-coder
openai      disabled      no key             gpt-4o-mini

state       whether a run with no --provider picks it
configured  whether Relic has what it needs to build the call. It does
            not contact the provider, so a local server that is not
            running still reads yes

a run with no --provider uses: groq
```

(That is the table on a machine with `GROQ_API_KEY` set. Without one, `groq`
reads `no key` and a plain run refuses rather than silently falling back.)

Five rules keep the whole thing from being reckless:

1. **Relic only reverses its own decisions.** A provider with `enabled = false`
   and no decision record was switched off by a person, deliberately, and is
   never switched back on automatically — and is never re-measured either.
2. **A provider is judged on its best model**, so one weak model does not retire
   a working adapter. That is why `groq` came back on `gpt-oss-120b` rather
   than staying retired on `gpt-oss-20b`'s 12%.
3. **Nothing under `min_samples` is judged at all**, in either direction. A
   short run cannot retire a model on two files, and — the half that is easier
   to get wrong — a two-file smoke run cannot *rescue* a model that just failed
   the full corpus, because the sample floor is applied before the best model is
   picked rather than to the winner afterwards.
4. **The model that earned the verdict becomes the configured one.** Measuring
   that one model is better and then sending every run through the other one is
   a report, not a decision. A model with no eval record of its own is left
   alone: an unmeasured pin is not evidence, so it is not overruled.
5. **Nothing is deleted and nothing is hidden.** Every decision stays in the
   file with its evidence, a rewrite keeps every key it found including the ones
   this version does not understand, and `relic.toml` says in its own header
   that comments are the one thing a machine write cannot preserve.

**Disabled means "not picked by default", not "unavailable".** `relic refactor
--provider mock` still works, which is why the keyless quickstart above still
works, and a retired provider is re-measured on every later eval so it can earn
its way back without anyone remembering to type its name. A tool that only ever
retires other people's choices is not measuring anything.

---

## Models

| Provider | What it is | Key | Adapter |
|---|---|---|---|
| **Open-weight via Groq** | `gpt-oss-120b`, `gpt-oss-20b`, `qwen3.8-27b`. The default, and what every measured number below came from | `GROQ_API_KEY` | `providers/groq.py` |
| **Claude (Anthropic)** | Messages API — its own auth header, schema key, response block type and usage fields | `ANTHROPIC_API_KEY` | `providers/anthropic.py` |
| **OpenAI** | chat completions | `OPENAI_API_KEY` | `providers/openai.py` |
| **Open-weight via Ollama** | the same class of model, local, no key, no egress | none | `providers/ollama.py` |
| **Offline** | deterministic, no key, no network — the baseline everything is scored against | none | `providers/mock.py` |

Every one is unit-tested against faked HTTP **at the host it would really
call** — `api.groq.com`, `api.openai.com`, `localhost:11434`,
`api.anthropic.com` — asserting the URL, the auth header, the key environment
variable and the payload, so a wrong base URL or a mistyped key variable fails a
test rather than shipping. Six such defects were planted to check that; each one
failed a named test.

**Every number in this README came from a provider that actually ran**, and the
scorecard names which model produced it. The Claude, OpenAI and Ollama adapters
ship and are tested; they have not been scored here.

**"OpenAI-compatible" is not one API, and the differences are silent.** Claude's
Messages API marks `temperature`, `top_p` and `top_k` deprecated and rejects
them with an HTTP 400 on models after Opus 4.6, so Relic sends none of them —
sending `temperature: 0.1`, which is its own default, is enough to lose every
file. Ollama's compatibility layer lists `tool_choice` as unsupported and reads
the cap from `max_tokens`, and ignores both of the fields OpenAI and Groq want,
so Relic sends what Ollama documents and says in the error that nothing could
have forced the call. Both read from the vendors' own docs on 2026-09-14.

**Results come back as tool-call arguments, not prose.** Each task declares a
JSON schema and the model is required to call it (`tool_choice: required`). The
previous version asked for a fenced code block and split the reply on triple
backticks, which breaks the moment a model adds a preamble, nests a fence inside
a docstring, or returns two blocks. Now a reply that is not a valid tool call is
an error with a message that says what to do, instead of half a markdown fence
written to a source file.

Rate limits are handled by reading the server, not guessing: `Retry-After` and
the `x-ratelimit-reset-*` headers are honoured, in both plain seconds and the
`39.667s` / `25m55.199s` form, capped at one window. That lives in
`providers/http.py` and both transports use it — it used to live inside the
OpenAI-compatible adapter, so on Claude the first 429 lost the file and the
tokens already spent on it.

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

Add `[providers.together]` to `relic.toml` and that is the whole change: the
registry imports every module in the package on first use, so there is no
central list to keep in sync. Then `relic eval --provider together` puts it on
the same table as everything else.

A model with a different wire format needs a class instead of four lines —
`providers/anthropic.py` is that case, at 138 lines, and it still shares the
retrying and rate-limit handling with everything else.

**Model ids go stale.** Every id in `.env.example` is a snapshot, and a vendor's
public documentation is not a promise about your account: the Groq docs list
`llama-3.3-70b-versatile`, and the account used for the numbers above could not
serve it. `relic providers`, shown in the previous section, prints what Relic
actually resolved, so that is visible before a run rather than inside one.

---

## Limits

Stated plainly, because the gates only mean something if the boundaries are
known.

- **Python only**, one file at a time. It will not restructure how modules fit
  together, and it does not follow imports.
- **The tests pin today's behaviour, bugs included.** That is the point, but it
  means the suite is a safety net, not a quality check: if the original returns
  `None` on an empty list, the tests will require that forever.
- **Mutation score is a sample, not a proof, and a small one.** Up to twelve
  single-site defects across five operators is evidence that a suite can fail.
  It is not a guarantee that it catches every possible change, and the default
  70% threshold is a judgement call, not a theorem. The budget is spread across
  the file rather than spent on the top of it, but twelve defects still cannot
  reach every function: on this repository's own highest-ranked file they land
  in 7 of 13 top-level symbols. A high score means the suite is able to fail,
  not that it would catch anything you could do to the file.
- **The generated suite loads its module by file path**, which is what lets it
  be collected where it is committed, inside a package as well as beside a loose
  file. A module that uses relative imports will not load that way, and the
  offline provider cannot execute one either.
- **The sandbox is containment, not a security boundary.** Stated in full in
  the pipeline section above, because it is worth reading before the rest.
- **The offline provider executes the target module** in a separate interpreter
  to observe its behaviour. Do not point it at code with import-time side
  effects.
- **The AST rewrites normalise formatting and drop comments**, because they go
  through `ast.unparse`. Hosted models return the file themselves and keep
  their own formatting.
- **High-branching files are often skipped**, because a generated suite around
  them rarely clears the mutation threshold. That is the guard working, and it
  means Relic is most useful on the middle of the distribution.
- **Nothing is ever pushed or merged.** Relic opens branches and stops. It has
  no path into your default branch, on purpose.
- **Cost is unbounded per file but bounded per run.** `--max-files` is the only
  brake and it belongs to the run id, not to the command; there is no token
  budget.
- **`relic eval` also re-measures the providers it retired**, which is what
  makes the automatic re-enable reachable and what makes each eval a little
  more expensive than the enabled list suggests. A provider a *person*
  disabled is not re-measured.

---

## Development

```bash
make install     # venv + dev extras
make check       # ruff · ruff format --check · mypy --strict (src AND tests) · pytest --cov
make demo        # offline run on legacy_demo.py
make demo-watch  # offline unattended run on a throwaway repo, branches and all
make eval        # score every enabled provider, and re-measure the retired ones
make scorecard   # print the table
```

CI runs those same checks on Python 3.11 and 3.12, plus two end-to-end runs of
the packaged CLI with every provider key blanked: one that decides and writes
nothing, and one that actually branches, commits and checks the checkout came
back. `--dry-run` never reaches the code that writes, which is where the
expensive mistakes are.

```
src/relic/
  scanner.py       rank candidates, and say why            mutation.py    plant defects, check the suite catches them
  analysis.py      complexity, size, existing tests        sandbox.py     run generated code with no keys and no way home
  pipeline.py      the four gates                          apply.py       write the result, one branch per file
  watcher.py       unattended runs                         ledger.py      the resumable record
  evaluator.py     score a provider over the corpus        scorecard.py   compare, retire the weak, adopt the best
  characterize.py  offline test synthesis                  rewrites.py    offline AST refactors
  providers/       one file per model                      prompts.py     task prompts and tool schemas
  providers/http.py  retries and rate limits, shared by every hosted adapter
```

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
