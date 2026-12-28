# SQL review policies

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

## Single-batch loss probability

[Risk](risk.py) takes the same budget counts and the number of cases
where Q spoils an initially correct empty result. It computes the largest
probability of a strict loss against any feasible I/M schedule selected
before the allocation draw. The threshold is inclusive and must hold
separately at every larger quota. It returns `None` if no quota qualifies.

```python
from theory.risk import Risk, joint_quota
from theory.transfer import Budget

# Discovery BIRD with Gemma, from results/quotas.csv. No correct empty spoils.
batch = Budget(1239, 70, 32, 11, 22, 33)
r = Risk(batch, negative=0)
assert round(100 * float(r.loss(73)), 2) == 26.12
assert r.threshold() == 77
assert joint_quota(batch, negative=0, upper=0) == 77
```

The [evaluation](../studies/repair_e15/evaluate.py) builds the budget
from the paired I, M and Q scores. It computes K∗, K95 and the smallest
quota that meets both criteria. Sampling targets the empty agreements
first, then keeps a uniform subset of the original nonempty reviews.
No new model or question is sampled in the probability calculation.

`protected_plan` checks if the quota covers every empty agreement and
every planned nonempty review. It keeps the old schedule if those calls
would exceed the quota. A blanket guarantee of no losses still requires
L ≥ 0 for the target batch.

```bash
python3 -B theory/test_risk.py
```

The test enumerates small schedules, retained subsets and four tolerances.
It checks all 79,365 individual quota risks, plus joint thresholds and
the fallback rule on smaller instances.
