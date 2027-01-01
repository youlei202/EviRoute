# SQL review policies

The [budget frontier](../supplement/frontier.py) computes the persistent
quota for every incumbent cap in the [current paper](../README.md).
This directory contains the earlier allocation and audit algorithms.

[transfer.py](transfer.py) contains the two policy changes, a batch
allocator, a scan of all quotas and a shared reference audit. The
[paper guide](../paper/README.md) defines the actions and identifies
the records used for each comparison.

## Make decisions before the next database call

`override(empty, actions, k, rng)` implements Algorithm 1. Its inputs are
the empty-agreement flags, a schedule of I and M actions, an optional
review quota and an optional random generator. Each M consumes a slot.
With no batch quota, replace the action on every empty agreement by Q.
Under a quota, sample empty agreements uniformly without replacement, then
use any remaining slots to retain a uniform sample of planned M calls
on other agreements. All unselected requests stop.

`clip(action, different)` implements the field restriction. It switches
C to Q when their proposed sets differ and preserves C on equal sets.
Both changes use information available before the agent fetches examples.

```python
from random import Random
from theory.transfer import clip, override

empty = [True, False, True, False]
old = ["I", "M", "I", "M"]
assert override(empty, old, k=2, rng=Random(7)) == ["Q", "I", "Q", "I"]
assert clip("C", different=True) == "Q"
```

## Score fixed outputs

For each empty agreement, subtract the better of I and M from the
correctness of Q. Summing gives the minimum gain L over I/M schedules.
For each change of fields, count a loss if C alone beats Q. Their sum
is the maximum loss U of replacing C by F in any schedule over I, M,
Q, F and C. The offline comparisons can use hindsight. The scheduling
rules above read no reference labels.

[Policy costs](../policy_costs.csv) lists six schedules per group.
In the E matrix the first digit of each cell gives the correctness of
the better of I and M. In the D matrix it gives the correctness of C.
The second digit always gives the correctness of Q. For example,
the BIRD Qwen row gives L = 35 − 1 and U = 2.

## Scan all review quotas

`Budget.scan(u)` implements Algorithm 2. It streams triples of quota,
minimum expected gain and maximum loss for K from zero to N. An integer
pointer only moves forward, so all quotas take linear time and constant
working space beyond the inputs and output. The CSV exporter saves every
point, including each exact numerator and denominator. `Budget.lower(k)`
computes an individual lower bound using an integer square root.

```python
from theory.transfer import Budget

batch = Budget(n=1152, e=97, s=39, g_empty=5, g_other=26, loss_other=22)
first = next((k for k, lower, upper in batch.scan(u=2) if lower > upper), None)
assert first == 83
```

Here e counts empty agreements and s is Q's net gain over I on them.
The two g counts record M's wins over I inside and outside that set.
The last count records M's losses outside it. The quota counts reviews.
SQL and token costs can vary per review.

## Recover the four margins

`label_plan` selects a reference group when any history in it has
different I, M or Q outputs on an empty agreement, or different C and Q
outputs on a change of fields. `audit` requests each selected group once.
It shares the result across wordings and models on a fixed snapshot.
The replay simulates lookups by revealing the stored reference IDs only
for those histories. A separate full-label pass checks the margins.

Across the four groups, 157 of 2,537 reference lookups recover all four
per-request margins L − U. Necessity assumes that the reference for each
key can independently equal any observed bag or a value outside the
observed support. This cost applies after action outputs have been
recorded. The quota curves require additional labels.

## Check the implementation

Run from the repository root with Python 3.12 and assertions enabled.

```bash
python3 -B theory/check.py
python3 -B verify_scan.py
python3 -B theory/transfer.py --out policy-results
```

The first command checks the six [result files](results), the quota
plot, 11,298 exhaustive schedule cases and 1,764 paired support cases.
The second compares the scan with direct maximization on small count
tables and checks the first strict crossing and its persistence on
all four recorded curves. The third exports a new directory of CSVs.

## How many slots make the gain reliable?

[Risk](risk.py) evaluates one batch at a fixed field budget. The inputs
are the same budget counts and the number of cases where Q spoils an
initially correct empty result. For an integer target `c` at least
zero, `Risk(batch, negative, target=c).loss(k)` gives the largest
probability of gaining fewer than `c` correct answers over any feasible
I/M schedule. Each schedule is chosen before the allocation draw. The
probability comes from sampling calls without replacement. Outputs and
reference labels stay fixed.

`threshold(limit)` finds the first positive quota where the failure
probability is at most `limit` there and separately at every larger
quota. Its default is 1/20. It returns `None` if no quota qualifies.
For a nonempty batch and a limit below one, the threshold exists
exactly when L ≥ c. The implementation uses exact fractions and takes
O(N + e² log(N + 1)) arithmetic operations including the initial scan.

* The default target of zero permits ties with the old schedule and
  gives K95, the quota for avoiding a regression.
* A target of U + 1 gives K⁺95, the quota for strictly beating the maximum
  loss from restricting field selection. When k ≤ U, the old schedule
  that always stops already forces failure against either U or k.
  When k > U, the field loss bound is U. If L ≤ U, even a single
  quota has worst-case success probability at most one half.
* `joint_quota` gives the larger of K95 and the first strict crossing
  in **expectation**, K∗, when both exist. A batch can meet these two
  criteria well before reaching K⁺95.

## Two cutoffs for a positive gain

Corollary 1 gives a constant-time test once the batch counts are known.
For c > 0, target_phase(batch, c) returns one of three values.

| Value | Condition | Consequence |
| --- | --- | --- |
| examples | c ≤ L − b | The persistent quota is at most e. |
| retention | L − b < c ≤ L | The quota must allow some old calls to survive. |
| infeasible | c > L | At every quota some schedule limits the chance of success to at most half. |

Here L = s − a, a and b count profitable old reviews inside and outside
E. In the first case, reaching c over every old schedule takes exactly
the quota for gaining c + a + b against immediate return. Against
immediate return alone, the largest persistent gain is s.
See the [fixed-target check](../studies/repair_e17/README.md).

The Spider Qwen batch with two tables and eight columns per table has
U = 16. At 282 slots the minimum expected gain exceeds 16, yet
guaranteeing at least 17 extra hits with 95% probability takes 560 slots.

```python
from fractions import Fraction
from theory.risk import Risk, joint_quota
from theory.transfer import Budget

batch = Budget(1406, 125, 43, 21, 15, 11)
u = 16
assert Risk(batch, negative=3).threshold() == 112
assert batch.lower(281) == u < batch.lower(282)
assert joint_quota(batch, negative=3, upper=u) == 282
advantage = Risk(batch, negative=3, target=u + 1)
assert advantage.threshold() == 560
assert advantage.loss(559) > Fraction(1, 20) >= advantage.loss(560)
```

### Compare with one known schedule

`fixed_risk(effects, k, inside, outside, target=c)` returns the exact
failure probability for a given schedule. Supply two triples of counts
ordered by gain (+1, 0, −1). The first counts Q minus I on all empty
agreements. The second counts M minus I on scheduled nonempty agreements
only. The integer `inside` sums M minus I on scheduled empty agreements.
For a strict comparison set `c = min(k, u) + 1`. A fixed schedule can
lose a hit on one request and the new schedule can rescue another,
yielding two extra hits with just one slot.

```python
from theory.risk import fixed_risk

assert fixed_risk((1, 0, 0), 1, 0, (0, 0, 1), target=2) == 0
```

`protected_plan` checks if the quota covers every empty agreement and
every planned nonempty review. It keeps the old schedule if those calls
would exceed the quota. A blanket guarantee of no losses still requires
L ≥ 0 for the target batch.

### Check the probabilities

```bash
python3 -B theory/test_risk.py
```

The test enumerates schedules and retained subsets on 9,867 count
configurations through N = 8, including empty batches and zero quota.
It checks 79,365 risks of regression and 652,795 strict comparisons
for every U from zero through N, plus thresholds at four tolerances.
Through N = 6 it checks 22,022 fixed-schedule cases for target zero and
111,683 for positive targets. It also checks the joint criterion,
fallback rule and the Spider example above.
