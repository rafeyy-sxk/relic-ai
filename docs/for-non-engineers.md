# Relic, for people who do not write Python

This page is for anyone who has to decide whether to let this thing near a
codebase, or who has been handed its output and needs to know what it means.
There is no code in it.

---

## What it is

Old code is expensive. Not because it is broken, but because it is hard to
change: nobody remembers why it does what it does, so every edit is a risk and
every risk gets priced into how long work takes.

Relic is a program that goes through a codebase on its own and tidies up small
pieces of it, without changing what any of them do. Nobody sits with it while
it works. When it is finished it hands back a list of proposed changes, one at
a time, each with the evidence that it is safe, and a person decides what to
accept.

## The problem it has to solve first

You cannot safely tidy code you do not have tests for, and old code usually has
no tests. So Relic writes the tests first.

That creates a second problem, and it is the one that matters. **A test can
pass without proving anything.** A test that says "two plus two is four" will
pass before a change and after it, no matter what you did to the code in
between. A safety net full of tests like that looks exactly like a real one on
the report, and catches nothing.

## How Relic proves its own tests are real

Before trusting the tests it wrote, Relic breaks the code on purpose.

It takes the original code and makes a small, deliberate mistake in it: a
"greater than" becomes a "less than", a number changes by one, a "plus" becomes
a "minus". It does this twelve times, one mistake at a time, and each time it
runs the new tests against the broken version.

Good tests notice. They fail, because the code no longer does what it did.

If the tests do not notice, they were never protecting anything, and Relic
**stops and leaves that file alone**. It does not tidy code it cannot prove it
is watching.

That check is the heart of the tool, and it is the reason a file being skipped
is a good outcome rather than a failure.

## The four checks every file has to pass

Nothing is changed until all four have passed. If any one fails, the file is
left exactly as it was.

| | The question | What failing it means |
|---|---|---|
| 1 | Do the new tests pass on the code as it stands today? | The tests describe something other than this code, so their opinion is worthless. |
| 2 | Do those tests notice deliberate breakage? | The tests are decoration. Nothing is protecting this file. |
| 3 | Do the tests still pass after the tidy-up? | The tidy-up changed what the code does. Exactly what we were watching for. |
| 4 | Is the code actually simpler now? | The change is churn. It would cost someone a review for no gain. |

## What it refuses to do

- It never changes a file it could not first prove it was watching.
- It never touches your code until all four checks have passed, so a failed
  attempt leaves nothing behind to clean up.
- It never works on a codebase with unsaved changes in it, so its work can
  never be confused with yours.
- It stops after a set number of files per run.
- It never sends anything anywhere. It proposes; a person merges.

## How to read a scorecard

Different AI models are the engine underneath. They are not equally good at
this, they change every few months, and the only way to know which is worth
paying for is to measure.

So Relic gives every model the same eight sample files and prints what each one
managed:

```
provider                     model  applied  success  net ok  mutation   cx  lines    time  tokens
----------  ----------------------  -------  -------  ------  --------  ---  -----  ------  ------
groq              qwen/qwen3.8-27b      6/8      75%     75%      100%  -18     +0  530.1s   21001
groq           openai/gpt-oss-120b      4/8      50%     62%       95%  -14   +156  113.2s   20925
mock        deterministic-rewrites      2/8      25%    100%       71%   -7    -28   13.3s       0
mock-naive          naive-rewrites      2/8      25%    100%       71%   -7    -28   13.5s       0
groq            openai/gpt-oss-20b      0/8       0%      0%        0%   +0     +0  155.3s   19785
```

Those are real numbers from a real run on 2026-09-14. **Look at the last row.**
That model spent almost exactly as much as the one above it and produced
nothing usable at all. It is from the same company, on the same service, in the
same family as the model that managed half. Nothing except running it would
have told you that.

- **applied** — how many of the eight files it got all the way through.
- **success** — the same thing as a percentage. This is the headline number.
- **net ok** — how often the tests it wrote at least described the code
  correctly. A low number here means the model is writing tests about code it
  did not read properly.
- **mutation** — of the deliberate mistakes, what share its tests caught. This
  is the quality of the safety net, and it is the number that separates a model
  that is genuinely careful from one that produces convincing-looking output.
- **cx** — how much simpler the code got. A bigger negative number is better.
- **tokens** — what the run cost. Zero means a model that runs on this machine
  for free, not a missing measurement.

**A high "net ok" with a low "mutation" is the interesting failure.** It means
the model wrote tests that run, pass, and protect nothing. Without the mutation
column that model would look fine.

## What happens to a model that is not good enough

Nothing, if it is left to people. That is the point.

So when a model's success rate falls below the agreed line, over enough files
for the number to mean something, Relic switches it off itself and writes down
why: the date, the measurement, the line it fell below, and how many files that
was based on.

It works the other way too. A model that gets better, or one switched off after
a bad afternoon, is switched back on when it clears the line again. Otherwise
the first bad result would be permanent, which is not measurement, it is a
grudge.

Anyone can ask for the reasoning:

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

Nothing is deleted and nothing is hidden. Every decision stays in the file, in
order, and any of them can be overridden by hand in one line.

**One thing it will never do: switch a model back on that a person turned off.**
It only reverses its own decisions. If someone decided a model should not be
used, that decision stands until they say otherwise.

## The honest limits

- It works on Python only.
- It works on one file at a time. It will not restructure how files fit
  together.
- It makes small, local improvements: replacing a hand-written loop with the
  built-in that does the same thing. It is not a redesign.
- The tests it writes describe what the code does **today**. If today's
  behaviour is a bug, the tests will faithfully preserve the bug. That is
  deliberate — the job is to change the shape of the code without changing what
  it does — but it means these tests are a safety net, not a quality check.
- A file with a lot of branching may be skipped because the safety net around
  it could not be made strong enough. That is the tool working, not failing.

## What a person still has to do

Read the change and merge it. Relic opens a branch per file and stops. It has
no ability to put anything into your main codebase, and that is on purpose.
