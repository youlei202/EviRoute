# How many review slots does a strict advantage require?

This post hoc analysis reuses the recorded discovery batches and the 14
reserved BIRD databases from [E15](../repair_e15). E15 fixed the primary
6×24 test before scoring the reserved batches. We chose the additional
comparisons here after seeing those results. All reference labels, model
outputs and field budgets are unchanged.

Run the offline check from the repository root with Python 3.12. It uses
the standard library and the archived scores.

```bash
python3.12 -BS studies/repair_e16/verify.py
```

Pass `--output` with a new directory name to keep the six regenerated CSVs.
[verify.py](verify.py) checks file hashes, reproduces the E15 quantities
shared by both analyses and compares each generated CSV byte for byte.
[frontier.py](frontier.py) scans every quota and checks that the exact
[threshold algorithm](../../theory/risk.py) returns the same first
persistent quota. The verifier also checks the plotted example directly
with binomial coefficients over its central range.

## Three criteria

An incumbent schedule stops (I) or requests a masked review (M) at each
of N agreements, using at most K reviews. The rewrite gives priority to
the e empty agreements (E) with field evidence (Q). It samples uniformly
if E exceeds K. Any remaining slots retain as many of the incumbent's
other reviews as possible, sampling uniformly if needed.

The gain Δ is the change in correct answers relative to the incumbent.
L_K is the smallest expected gain over those schedules. U_K = min(K, U)
bounds the benefit of letting drafts change the fields shown. Each risk
below maximizes a failure probability over incumbent schedules. Only
the rewrite's random allocation varies, conditional on the recorded batch.

| Column | Criterion |
| --- | --- |
| `Kstar` | First K with L_K > U_K. |
| `K95` | First positive K with probability of Δ < 0 at most 5% at each quota from K through N. Ties count as safe. |
| `strict_over_U_95` | First positive K with probability of Δ ≤ U_K at most 5% at each quota from K through N. |
| `joint` | Larger of Kstar and K95 when both exist. This combines the expectation and safety tests. |

These guarantees apply separately at each quota. A blank threshold means
the criterion has no solution. At K ≤ U, stopping is a feasible incumbent
against which Δ cannot exceed K. Thus the worst strict failure probability
is one there. At larger K the target is U + 1. For a specified incumbent
we always use the exact target min(K, U) + 1.

## Results

- [caps](results/caps.csv) has four budgets per discovery batch and the
  original 6×24 budget for each reserved batch. A cap limits the tables
  and columns per table. On E, `s` sums Q − I and `losses` counts its
  negative terms. Counts `a` and `b` are M − I wins inside and outside
  E. `loss_other` counts M − I losses outside E. L = s − a and G = L − U.
  The `R` and `strict` percentage columns give failure probabilities at
  Kstar or immediately before and at the corresponding 95% threshold.
  `max_strict_success_pct` is the highest guaranteed strict success
  probability over all positive quotas.
- [example](results/example.csv) covers all 1,407 quotas on Spider Qwen
  at 2×8. K95 is 112. Expected gain exceeds 16 at K = 282, where the
  worst probability of exceeding 16 is only 40.44%. It reaches 95%
  at K = 560.
- [transfer](results/transfer.csv) applies each BIRD discovery fraction
  to reserved BIRD, rounding up. The transferred strict quotas of 82
  and 58 have worst strict failure probabilities of 99.987% and 100%.
- [incumbent](results/incumbent.csv) uses three specified schedules per
  6×24 batch. `stop` uses I throughout. `masked_pos` takes up to K
  positive scores and `masked_topK` fills K slots. Both rank by decreasing
  score and then increasing request ID. `queue` counts available calls.
  `max_pct` and `argmax` give the peak regression risk and its first
  positive quota. The columns ending in `_at_e` give the incumbent's gain
  over I, the number of displaced M calls outside E and the rewrite's
  gain over the incumbent at K = e. Both thresholds scan every quota
  because the chosen prefix may change with K.
- [contrast](results/contrast.csv) subtracts each narrower G from the
  wider G on matched histories. `delta` counts answers and `delta_pp`
  gives 100 × delta / N. We resample whole databases 4,000 times with
  seed 20261227, keeping the paired histories together. The percentile
  intervals in percentage points use nominal levels of 95%, 98.75%
  and 99.75%. The last two divide the 5% tail budget across four groups
  per contrast and all 20 listed comparisons, respectively. These
  exploratory intervals describe sensitivity to database composition.
- [sensitivity](results/sensitivity.csv) removes each represented database
  separately and reports the range of G, listing tied databases with
  `|`. On Spider Qwen 2×8, omitting bakery_1 brings G from 6 to 0.
  On BIRD Qwen 2×8, omitting language_corpus brings G from −3 to 1.

Probabilities use exact fractions before display rounding. Percentage
columns use eight decimal places except for `max_pct`, which retains
small positive risks. Displayed zeros can reflect rounding.

## Refitting the masked incumbent

[masked.py](masked.py) predicts M − I with the [E15 forest](../repair_e15/rank.py)
and its pre-review features. The E15 selector predicts Q − I. Both use
200 bootstrap trees, at least ten samples per leaf, all features and seed
11. [Archived scores](data/masked.jsonl.gz) store panel, model, database,
request ID and predicted gain rounded to 12 decimals for 6,645 agreements.

Each discovery score excludes the scored database from training. We pool
the folds for each model and panel. A database's labels can therefore
affect the cutoff through predictions for other databases. This pooled
queue is a retrospective diagnostic. Both reserved queues use models
trained solely on discovery BIRD.

To reproduce the archived scores use Python 3.12, scikit-learn 1.6.1,
NumPy 2.5.5 and SciPy 1.18.1.

```bash
study=studies/repair_e16
scratch=$(mktemp -d)
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python3.12 -B "$study/masked.py" "$scratch/masked.jsonl.gz" --workers 8
cmp "$scratch/masked.jsonl.gz" "$study/data/masked.jsonl.gz"
```
