# Supplementary material

**Budget Amplification in Evidence-Guided SQL Review for Data Agents**

Hongrun Ren, Yun Xiong, Haixu Xiong, Yangyong Zhu, and Lei You.
Yun Xiong and Lei You are the corresponding authors.

[Supplementary PDF](../supplementary.pdf) · [Main results](../README.md)

## Run the checks

Run the commands in this guide from the repository root with Python 3.12.
The code, inputs and reference outputs are in this checkout.

    python3.12 -BS reproduce.py
    python3.12 -BS reproduce.py --full

The full command also checks the input manifests and replays the archived
decisions. It regenerates the coordinates and frontier tables in a temporary
directory before comparing the files byte for byte. Add `--verbose` to see
the results of each check. The individual commands below let you inspect
one analysis at a time. Running the generators directly writes to their
respective paths in the checkout.

## Reading the main tables

[Table 1](../tables/table1.csv), [Table 2](../tables/table2.csv),
[Table 3](../tables/table3.csv) and [Figure 4(b)](../figures/pool.csv)
are available in CSV format. To rebuild them in a new directory, run

    python3.12 -BS supplement/main_results.py --output my-results

Tables 1 and 2 use `screen.csv` and `selection.csv` from
`studies/repair_e15/results/`.
For Table 2, read `gain` in rule order `M`, `E`, `uniform`, `length`,
`distance`, `forest`, `all`. Only `M` hides the sampled values.
`evaluate.py` assigns equal inclusion probabilities to candidates tied
at the cutoff, so the gains can be fractional. For example, Distance on
BIRD with Gemma gives 4.33 expected additional correct answers.
For each model and benchmark, both forests use leave-one-database-out
predictions on discovery. Reserved BIRD predictions use the discovery BIRD
training data. Table 2 uses the visible-gain scores from `repair_e15/rank.py`.
Incumbent queues use masked-gain scores from `repair_e16/masked.py` and
break ties by increasing request ID.

Table 3 uses `tables/maincaps.tex`. Its retention percentages apply to
queues containing all repairs and otherwise only neutral reviews. The
quota calculation still includes queues with harmful reviews.

## Audit the aggregate counts offline

With Python 3.12 and assertions enabled, run

    python3.12 -BS supplement/check.py

This script requires only the standard library, including sqlite3. It reads
the four aggregate CSVs in this folder's data/ directory. It counts subsets of
retained calls and scans every positive quota in the 16 discovery settings.
It compares the two thresholds and individual boundary probabilities for
each of 912 rows, taking percentages to the eight decimal places used in
the records. Section A uses the complementary count of dropped calls.

For each of 756 single-database deletions the script checks the remaining
counts. When L is below 17 it checks infeasibility. Otherwise it checks the
quota and its predecessor. If the threshold is at or below e, it also
checks every subsequent early quota through e. Theorem 3 covers the
monotone part after e. The script regenerates the numerical columns in
Table S5, checks the transfers in Table S7, sums the costs in Table S8,
and runs the three queries in trace.sql on an in-memory database.
These are conditional calculations on frozen outcomes. The aggregate
counts cannot establish whether a model answer was correct.

## Two-budget analysis

Run the following checks and generators from the repository root.

    python3.12 -BS supplement/enumerate_checks.py
    python3.12 -BS supplement/audit_frontier.py
    python3.12 -BS supplement/replay_budgets.py .
    python3.12 -BS supplement/shares.py
    python3.12 -BS supplement/plot_data.py

The implementation in `frontier.py` returns the complete array of persistent
thresholds indexed by the old cap. It uses N+1 as the infeasibility marker.
`enumerate_checks.py` compares it with direct enumeration for all joint
effect multisets through six histories. `audit_frontier.py` computes
1,077,300 entries across the 912 configuration and target pairs, checks
the diagonal, and recomputes the interpolation examples. It writes
`data/scenarios.csv` and `data/spider-frontier.csv`.

`replay_budgets.py` checks the class quotas, two designs for the frozen
queues, 2,937 single-score perturbations, 40 database deletions and
1,000 database bootstrap draws in the running example. The `.` argument verifies the two extra inputs
against the archived predictions and outcomes. `shares.py` regenerates
`data/shares.tex` for Table S9. `plot_data.py` regenerates the coordinates
for Figure 3, Figure 4(c) and Figure S2, along with the archived Spider
frontier and workload plots. Section I.1 derives Figure 1 from the BIRD
Gemma counts at 1x4. Section I.2 uses BIRD Qwen at 2x8 for a separate
gain-of-one example.

| Additional file in data/ | Contents |
| --- | --- |
| plans.csv | Old cap, used slots, net inside gain and outside effects for each frozen plan. The anchors use the widest equal-budget quota at 17 or the empty count. |
| patterns.csv | Frequencies of joint binary outcomes on Spider with Qwen at width 2 by 8. The visible value -1 marks an unused action outside the priority set. |
| scenarios.csv | Thresholds at five shares for both anchors and the equal-budget fixed point count. Empty threshold cells denote infeasibility. |
| spider-frontier.csv | Required new quota and gap from cap 121 onward at width 2 by 8, target 17. |

## Data dictionary

A batch is one benchmark and model combination. In the CSVs, 32B denotes
Qwen3-32B and Gemma31B denotes Gemma 4 31B IT. The panel values bird and
spider refer to discovery. The reserved panel contains the 14 held-out
BIRD databases. A cap of 2x8 permits up to two tables and eight fields
per table.

| File under data/ | Unit and use |
| --- | --- |
| counts.csv | 784 database and setting rows. The 756 discovery rows cover four caps. The 28 reserved rows cover only 6x24. Sum within a setting to obtain the inputs in Section A. |
| targets.csv | 16 discovery settings times 57 integer targets from 0 to 56. Both comparators share the same target. Empty quota and probability cells indicate infeasibility. |
| omissions.csv | 756 reduced batches. The omit column identifies the removed database. The other fields describe the remaining batch. K95_c17 uses all old schedules and a fixed gain of 17. |
| costs.csv | Eight measured discovery totals for the two scopes of Table S8, before display rounding. probe_ms sums per-probe medians. |

For a row of counts.csv, N counts agreements. The counts p, z, ell
partition the empty agreements by the gain of Q over stopping. Their sum
is e and their signed difference p minus ell is s. The counts a and b are
profitable masked reviews inside and outside the empty group. loss_other
counts harmful masked reviews outside it. Thus r equals N minus e minus
loss_other. U counts candidate-only wins on changed field sets. stop_hits
counts correct first answers. For any batch L equals s minus a and G equals
L minus U. In omissions.csv, negative is the remaining value of ell.

In targets.csv the columns K95_all and K95_stop are persistent thresholds
against all feasible old schedules and against stopping. success_before_pct
and success_at_pct give the minimum success percentages at K95_all minus
one and K95_all. stop_before_pct and stop_at_pct give the corresponding
pair for stopping. A threshold of one uses quota zero as its predecessor.
The phase column describes the uniform comparison. absolute_target is
stop_hits plus c.

## Comparing sets of old schedules

    python3.12 -BS supplement/queue_audit.py
    python3.12 -BS supplement/queue_audit.py --source .
    python3.12 -BS supplement/time_frontier.py

The first command checks the 52 relative comparisons in `data/scopes.csv`,
the 16 score curves summarized by `data/idling.csv` and the rows of
Table S10. It checks the 97.46% and 0.12% preservation probabilities
in Figure 1(a), the quotas of 121 and 470 in Figure 1(b) and the
separate Qwen example in Section I. It uses only the supplied inputs.
The second command also reconstructs `data/prefix_counts.csv` using
the archived histories in this checkout. For each positive
prediction rank the file records the cumulative net inside gain and the
counts of outside repairs, ties and harms. Predictions enter in descending
order, with request ID as the tie breaker. Add `--export DIR` to write
derived outputs to another directory.

The relative comparison uses e as the reference cap for targets 0 and 1.
For target 17 the reference is the wide equal-budget quota. A fixed cap
keeps the original upper limit. Equal caps update it with the new quota.
The bounded versions also limit nonempty reviews. The moving limit follows
the number admitted by the predicted prefix at the current cap. The
static limit always uses the original cap's prefix. Known uses the exact
prefix. An infeasible target is encoded as `inf`. For score recovery,
`peak` is the maximum of the lower score bounds over all quotas.
`wide_peak_at_B0` restricts the wide rule to its original budget.

The timing program runs on Linux with assertions enabled. It reads all
input counts before the seven timed sweeps. The archived time and peak
resident memory log is in `data/frontier_timing.txt`. Results depend on
the machine. Only the exact computed quotas are checked for equality.

## Eligibility, retention order and incremental costs

    python3.12 -BS supplement/retention.py --exhaustive
    python3.12 -BS supplement/retention.py --source .

The first command verifies the two cap rules for every discovery width and
the two reserved full-width batches. It checks Table 3, Table S11,
the retention quotas behind Figure 5(b) and the token bounds in Section L.
With --exhaustive it compares the formula for ordered retention with direct
enumeration of all outside effect sequences of length at most six, zero to
three inside wins, and all caps and retention counts. With --source, it
also checks the input ranks, token histograms and reference groups against
the archived histories. Use --export DIR to write the derived files in a
separate directory tree.

| File under data/ | Contents |
| --- | --- |
| win_positions.csv | One-based ranks of profitable masked reviews among nonempty requests in descending prediction order with request ID as the tie breaker. |
| token_counts.csv | Incremental model tokens after drafting for full-width visible reviews on empty agreements and masked reviews elsewhere, on Spider with Qwen. |
| order.csv | For a gain of one, the fixed and equal quotas under three retention rules for all subsets, positive-prediction subsets or the exact predicted prefix. |
| positive.tex | Table S11, pooling only requests with a positive predicted masked gain for the old queue. |

The reserved Gemma case in Section 6.5 uses a retrospective target
of 12 and an initial cap of 145. The exact counts for the Forest prefixes
at 145 and 150 calls come from `prefix_counts.csv`. Section K uses the original wide reference cap for
a gain of 17. Section L separates changes of database mix from probability
over allocations on a fixed batch.

## Comparing selectors and checking the scores

Run both commands from the project root. They use the included tables.

    python3.12 -BS supplement/selector_paths.py
    python3.12 -BS supplement/arity.py

`selector_paths.py` reproduces Section M and checks the 54 database
deletions on BIRD with Qwen at 2x8, targets 16, 17 and 18 on
Spider with Qwen at 2x8 and the count bound in Section I.3. Each selector produces one
queue per old cap. A finite list requires the largest of the individual
persistent quotas. The program also takes the minimum floor across the
three selectors at every quota and checks that both calculations agree.
Use `--source .` to reconstruct the two order inputs from sealed
features and predicted gains and verify the repair and regression pairs
at 97 calls. Use `--export DIR` to generate a copy of the inputs and
outputs separately. Regeneration needs no raw SQL or model inference.

| File under data/ | Contents |
| --- | --- |
| selector_orders.csv | One sequence per batch and selector, using decreasing SQL length or Jaccard distance. W, N and L encode a masked win, tie and loss on an empty agreement. Lowercase codes are for nonempty agreements. |
| outside_order.csv | Nonempty requests in the positive forest pool on reserved BIRD with Gemma. Each row gives the request's one-based rank within this list under three orders and its signed masked gain. Take the scheduled forest prefix before applying an alternative order. |
| selectors.csv | Quotas at a gain of one for each of the three named selectors, the three lists tested separately (`all_three`), and all admissible queues. Fixed uses the empty count e. Equal uses B=K. |
| discovery.csv | Fixed and equal persistent quotas for all queues and first and persistent quotas for the learned prefix. Each discovery setting covers the targets from one through s minus a. These 332 combinations share records and some coincide in risk after coverage. |
| reserved.csv | Learned prefix at full width for the same target range on each reserved batch. Anchors are e, the equal-budget quota at zero gain against all queues and 150. |
| finite.tex and endpoints.tex | Rows of Table S14 and the target comparison in Section M. |
| empty_widths.csv | Histogram for 77 Spider agreements with a verified empty reference. A positive entry gives the column count of a matching bag. Zero marks a different bag. A blank denotes an unused action. |

The two BIRD splits have no verified empty reference among agreements.
`arity.py` compares the recorded and equal-width scores on Spider. It checks
that each affected history changes by the same amount under every relevant
action. This leaves all paired effects, and hence the quota inputs, unchanged.
Reconstructing the histogram itself needs the original action logs for
studies repair_e12 through repair_e14, including individual column counts,
and the two sealed Spider sweep files from repair_e15. These SQL-bearing
working records are outside the public archive. With
these records, use the following command to verify the supplied histogram.

    python3.12 -BS supplement/arity.py --source PATH_TO_ORIGINAL_RUNS --sweeps PATH_TO_SWEEPS

## Combining selector lists

    python3.12 -BS supplement/admission.py
    python3.12 -BS supplement/admission.py --source .

The first command checks the quotas for Figure 4(a), the admission
results for Figure 5(a), Table S15 and Figure S3 using the included ranks.
The second reconstructs the ranks from the archived records and
checks the same outputs. Use --export DIR to write separate copies. No
request content or reference answers are needed to define the eligible lists.

| File in data/ | Contents |
| --- | --- |
| pool_ranks.csv | Ranks for the masked-gain forest, SQL length and token distance. A forest rank of zero means ineligible. Uppercase W, N, L mark empty results with a masked win, tie or loss. Lowercase marks nonempty results. |
| admissions.csv | Fixed-cap and equal-budget thresholds, exact-count probabilities reported as percentages, outside limits, admission decisions and the seven pools at 150 and 200 calls. F, L and D are Forest, Length and Distance. A missing next_pct means the full cap passes. |
| pool_paths.csv | Persistent quotas for Forest alone, three separate selectors, any mix of their lists and all queues. missed_at gives each equal budget at or above Forest's persistent quota where another selector fails. |
| frozen.csv and frozen.tex | Data and coordinates for Figure S3. Only the caps change. The three lists stay fixed at depth 200. |
| admitq.tex, admitg.tex, mixing.tex | The first two files tabulate admission results for the cases in Figure 5(a). The last supplies Table S15. |

Only the incumbent is restricted to the pool. Figure 4(b) uses
`figures/pool-points.tex`. To recover each point from `pool_ranks.csv`,
use `prefix_stats` in `admission.py` with mask 7 (all three lists) and
evaluate `pool_success` for BIRD Gemma at 1x4 and target zero. At each
budget k, the rebuilt curve uses the pool at k. The frozen curve uses
the pool at 150 for k at or above 150. Figure S3 instead fixes the pool
at 200 and compares two budget rules. All probability tests compare integers
or exact fractions. Only table and CSV output rounds percentages.

The small-population checker enumerate_checks.py also verifies the transfer
in Corollary 2 whenever it observes strict amplification at a tested share.
It includes 290,620 zero-target checks at shares 0, 1/4, 1/2, 3/4 and 1.

## Inspect the messages and SQLite example

The unwrapped draft, review and system templates in messages/ use named
slots between pairs of at signs. The example files show the expanded
messages before applying the model chat template. The review system
message is common to Q, C, B and M. The SQL files give the actual sample
probes on the constructed visits database. The repair in trace.sql was
written by hand. No example response enters the empirical results.

## Rebuild from recorded histories

The histories and study code come from [revision 1ebe129](https://github.com/youlei202/EviRoute/commit/1ebe129fb84e5cf913f752bfcabf06ea8b963886).
They are included here. Run these checks from the current repository root.

    python3.12 -BS supplement/verify.py .
    python3.12 -BS paper/reproduce.py
    python3.12 -BS paper/test_evidence.py

The first command verifies the E15 to E17 input manifests, reconstructs
per-database counts and deletion thresholds, and checks the exported
coordinates, tables and message templates against the archived records.
The paper reproduction script also checks the small-batch enumeration in
Table S3 and independently rebuilds the target sweep from histories.

To execute the original planner on the example, use a Python environment
with SQLGlot 30.37.0. Omit the -S flag so Python can import SQLGlot.

    python3.12 -B supplement/verify.py . --planner

This additionally checks both generated probes and the Q, C and B messages.
To export generated files instead of comparing them, add --output followed
by a new directory. Neither workflow calls a model or downloads databases.
