# Matching a gain or an absolute score across field budgets

This retrospective analysis uses the same discovery outputs as
[E16](../repair_e16). Only discovery has multiple field budgets. E15's
frozen replication on 14 reserved BIRD databases used 6 × 24 alone.

Run these commands from the repository root with Python 3.12. The
verification needs only the standard library and the checked-in records.

~~~bash
python3.12 -BS studies/repair_e17/verify.py
python3.12 -BS paper/budget_figures.py
~~~

Pass the verifier a new directory via --output to keep the regenerated
CSVs. The renderer accepts its own --output directory for the two TeX
coordinate files. Without this option it checks the archived files.

## Holding the target fixed

A slot lets the agent review one request. A field budget limits the
number of tables and columns per table in a probe that supplies examples.
The old schedule can stop (I) or perform a masked review (M). The new
schedule gives examples to a uniform sample of empty agreements (E),
then retains a uniform sample of planned M calls outside E if necessary.
It never reviews a request twice.

[targets.csv](results/targets.csv) has 912 rows, one per combination of
four discovery batches, four field budgets and 57 integer targets c
from 0 to 56. This includes every feasible nonnegative target for the
two comparisons on these batches. For each comparator the quota is the
first positive K whose probability of gaining at least c answers is at
least 95% there and separately at every larger quota. A blank threshold
means the target is infeasible.

| Column | Meaning |
| --- | --- |
| N, e | Number of agreements and number of empty agreements. |
| s | Net gain when all e receive examples and all other requests stop, relative to stopping throughout. |
| L | Smallest full-quota gain over any old schedule. |
| L_minus_b | L less the number b of profitable old reviews on nonempty requests. |
| U | Maximum loss from restricting field choice. The old strict comparison uses c = U + 1 and can change targets across widths. |
| c, K95_all | Common target and its quota against every feasible I/M schedule. |
| phase | For positive c, examples if K ≤ e, retention if K > e, infeasible if no quota qualifies. Target zero is labeled nonloss. |
| success_before_pct, success_at_pct | Worst success percentage at K − 1 and K, with K = K95_all. |
| stop_hits, absolute_target, K95_stop | Number correct under I, that number plus c, and the quota for reaching this absolute score when the old schedule always stops. |
| stop_before_pct, stop_at_pct | Success percentage for the absolute score at K95_stop − 1 and K95_stop. |

Both minima are over review quotas for this particular allocation rule.
The absolute comparison requires each width to deliver the same score
with the same reliability on its own draws. It imposes no pairing between
the two draws. Thresholds use exact fractions before percentage rounding.

## Where the extra slots go

For a positive target c, c ≤ L − b means examples alone suffice for the
uniform guarantee. If L − b < c ≤ L, extra capacity to retain old reviews
is necessary. If c > L no quota suffices. Against a scheduler that always
stops, all e examples yield s additional answers and there are no old
reviews to restore. The absolute target is then feasible exactly when c ≤ s.

On Spider with Qwen, stopping solves 1,030 requests. To guarantee 1,067
correct answers, select c = 37 and read K95_stop. The 6 × 24 probe takes
92 slots and the 2 × 8 probe takes 115. A target of 1,086 can only be met
by the widest probe. For the uniform gain c = 17, read K95_all instead.
The same two budgets need 121 and 560 slots.

[curves.csv](results/curves.csv) reports c = 17 for Spider with Qwen at
every quota and width. The visible column counts reviews with examples.
The remaining capacity can keep that many old calls at most. Actual
retention depends on the schedule. The last two columns report success
percentages for all schedules and for immediate return, respectively.
Figure 1 plots the former at 6 × 24 and 2 × 8. Figure 3 plots the cutoff
ranges and lists selected thresholds together with the E16 comparisons.

## Verification

[targets.py](targets.py) reconstructs the counts from paired histories
and calls the [exact risk algorithm](../../theory/risk.py).
[verify.py](verify.py) independently counts subsets of retained calls
using binomial coefficients. It scans all 18,884 positive quotas and
checks both sets of thresholds, the two cutoff tests, all 5,628 curve rows, the relation to
the absolute score before e and agreement with E16 at c = 0 and c = U + 1.
The [exhaustive tests](../../theory/test_risk.py) separately enumerate
small schedules and allocations to check the reduction to sorted prefixes.
