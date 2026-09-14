# Evaluation corpus

Eight small Python modules written the way real legacy code is written:
accumulator loops, manual min and max scans, index-based iteration, long
`if/elif` chains, and no tests.

They are deliberately small and deliberately dull. The corpus is not here to be
hard, it is here to be *stable*: every provider sees exactly the same eight
files, so a difference in the scorecard is a difference between models rather
than a difference in what they were asked to do.

Each module is:

- importable with no side effects, because the eval executes it;
- deterministic, with no clock, no randomness, no network and no filesystem;
- free of existing tests, so the generated safety net is the only cover there is.

| File | What it is | Shapes it contains |
|---|---|---|
| `billing.py` | invoice totals, discounts, tax | index loop, accumulator, max scan |
| `gradebook.py` | student grades | class, accumulator, max scan, if/elif chain |
| `inventory.py` | warehouse stock | class, accumulator, max scan, filtered append |
| `logstats.py` | counting things in log lines | branching append, counter, max-by-length |
| `orders.py` | order routing | nested if/elif chain, append, counter, accumulator |
| `payroll.py` | hours and overtime | threshold branch, accumulator, filter, max scan |
| `readings.py` | sensor readings | append, accumulator, min and max scans, filter |
| `textutil.py` | string helpers | append, accumulator, max-by-length, boolean branch |

To add a case, drop a module in here that meets the three rules above. It is
picked up on the next `relic eval` with no other change.
