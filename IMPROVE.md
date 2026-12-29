# The improvement loop

How to make the converter better in measured steps, for a person or an AI agent. The idea is borrowed
from [Harness²](https://github.com/google-research/harness2): try several changes, measure each one
the same way, keep only what helps, and write down what was learnt.

## The measure

```sh
python bench/score.py             # every case, about a minute; details in bench/out/results.json
python bench/score.py "dxf-*"     # some of them, while working
python bench/public.py            # real published files; needs a network connection
```

`bench/cases.py` holds the cases. Each states what must come out, worked out from how its input is
built. `supported` cases must pass, and CI fails if one does not. `backlog` cases are known gaps.

Every input counts once, so the score shows progress on this list only. It is not the share of real
files that convert.

## One round

1. **Measure.** Read [LESSONS.md](LESSONS.md), then run ruff, pytest and both scripts above. Keep the
   score. If a supported case fails, fix that first.
2. **Pick** the top one to three backlog items, worst first:
   1. a wrong model without a warning
   2. a crash
   3. a common file that is refused
   4. an error message that does not help
3. **Propose** two or three different approaches to each item, not variations of one. Give each its own
   branch and worktree, so that they cannot affect each other:
   `git worktree add ../try-<name> -b try-<name>`. Install it in its own virtual environment
   (`pip install -e .[dev,ai]`). With a shared one, the scorecard measures the wrong copy.
4. **Probe** each candidate alone: ruff, pytest and the full scorecard. Drop it if a test or supported
   case fails, or if the cases it was meant to fix still do. Between two that work, keep the
   smaller one.
5. **Compose.** Merge the winners one at a time into a new branch, and run everything again after each
   merge, `bench/public.py` included. Two good changes can be bad together: drop the one that
   lowers the score.
6. **Lock in.** Move the cases that now pass on every system in CI to `supported`, raise the number in
   `bench/baseline.json` to match, and update the limits in README.md.
7. **Record.** Add a dated line to LESSONS.md for each thing learnt, with its evidence. Include what
   did not work, so that nobody tries it again. Remove the worktrees.

Stop when a round neither raises the score nor adds a case. What is left needs a decision or a
sample file, so say which.

## Rules

- **Never change a case's expectation, tolerance or status, or lower the baseline, to make a change
  pass.** If an expectation is wrong, correct it in a separate change that shows why, from the input
  and not from the output.
- **Every bug found gets a case**, in the same change or before it, even if nobody fixes it yet. Work
  the expected result out by hand from the input.
- A new option may be added to a case's arguments. What must come out stays the same.
- Do not write code that recognises a case. If a fix would not help a similar file from a user, it is
  not a fix.
- Treat files from others as untrusted, do not commit them, and pin their SHA-256 in
  `bench/public.py`.
- Ask before adding a dependency, sending a drawing to a paid service, or publishing anything.
