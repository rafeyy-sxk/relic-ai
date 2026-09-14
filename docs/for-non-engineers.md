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
a "minus". It does this up to twelve times, one mistake at a time, spread down
the file rather than bunched at the top, and each time it runs the new tests
against the broken version. Twelve is a cap: a small file has fewer places to
break, and the report always says how many were actually planted.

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
- **It never writes over a file somebody else wrote.** If there are already
  tests sitting next to the file, it puts its own alongside them under a
  different name, or refuses the file and says why. It cannot overwrite work
  you have not saved anywhere.
- **If anything goes wrong while it is writing, it puts your project back the
  way it found it** — the branch you were on, the files you had — and reports a
  failure rather than a success.
- It stops after a set number of files per run, and that limit belongs to the
  run. Picking a stopped run back up does not give it a fresh allowance.
- It never sends anything anywhere. It proposes; a person merges.

## Is it safe to let it run code an AI wrote?

That is the right question, and the honest answer has two halves.

The tests it writes are run in a scratch folder outside your project, with your
API keys removed from the environment it can see, with its idea of "my home
folder" pointed at that scratch folder, and with a stopwatch that kills it and
anything it started. So a bad batch of generated tests cannot dirty your
project, cannot read your keys, and cannot leave something running afterwards.

**It is not a locked room.** The code runs as you, on your computer, and a
program written specifically to escape could reach the internet or write to a
path it names directly. Nothing short of a container or a virtual machine
changes that, and Relic does not pretend otherwise. Point it at code you would
be willing to run.

## How to read a scorecard

Different AI models are the engine underneath. They are not equally good at
this, they change every few months, and the only way to know which is worth
paying for is to measure.

So Relic gives every model the same eight sample files and prints what each one
managed:

```
provider                     model  applied  success  net ok  mutation   cx  lines    time  tokens
----------  ----------------------  -------  -------  ------  --------  ---  -----  ------  ------
groq           openai/gpt-oss-120b      6/8      75%     88%       94%  -23   +204  132.7s   24793
groq              qwen/qwen3.8-27b      3/8      38%     38%      100%   -7    -18  441.9s   14930
mock        deterministic-rewrites      2/8      25%    100%       69%   -7    -28   13.9s       0
mock-naive          naive-rewrites      2/8      25%    100%       69%   -7    -28   13.9s       0
groq            openai/gpt-oss-20b      1/8      12%     12%      100%   -1    +60  136.3s   22466
```

Those are real numbers from a real run on 2026-09-14. **Look at the last row.**
That model spent within a tenth of what the top one spent and finished one file
out of eight. It is from the same company, on the same service, in the same
family as the model at the top. Nothing except running it would have told you
that.

**And look at the second row before you trust any single number.** That model
has the best score in the "mutation" column and finished three files out of
eight — four of its attempts failed because a single request was larger than
this account is allowed to send in a minute. That is a limit on the account, not
a fact about the model, and the honest reading is "not comparable to the top row
until it is run somewhere with a bigger allowance". The same model scored 6 out
of 8 on an earlier run. One measurement is a sample, not a verdict.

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
grudge. For that to be possible it has to keep measuring the models it switched
off, so it does — they are re-run alongside the ones in use.

**And a switched-off model is genuinely not used.** That sounds obvious and it
is the part that is usually missing: it is easy to write the decision into a
file and carry on sending every job to the same model anyway. A run that is not
told which model to use picks from the ones still switched on. You can still
name a switched-off one by hand, which is how the free offline mode keeps
working after it is retired for being the weakest.

There is a third thing it does with the same numbers. If one model scores
better than the one currently set as the default, and both have been measured,
it makes the better one the default and writes the comparison down. Measuring
which model is better and then continuing to use the worse one is a report, not
a decision.

Anyone can ask for the reasoning:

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

Both of those happened on real numbers during the run in the table above,
because the weakest model was measured first. It switched the service off, then
switched it back on two commands later when a better model from the same service
cleared the line.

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
- Twelve deliberate mistakes cannot touch every line of a large file. A good
  score means the tests are capable of catching a change, not that they would
  catch every possible one.

## What a person still has to do

Read the change and merge it. Relic opens a branch per file and stops. It has
no ability to put anything into your main codebase, and that is on purpose.
