# Frozen replication and stress tests

Locked before generating predictions on the reserved databases. Parent analysis
and policy definitions come from EviRoute 7227fc8. The 14 database names and
the E12-v1 split already appear in studies/repair_e13/bird/manifest.json.
All 1,829 filtered training questions from these databases enter the screen
in original source order. No selection by reference, draft or planner outcome.
This is a new-database replication of a retrospective discovery, with public
data. Check for duplicate database snapshots. Do not tune on this split.

## Primary replication

Use both original pinned models with the E13 inference scripts, seed 11, prompt
and greedy settings. Screen the first two distinct SQL strings in order. Require
two successful executions with matching widths and identical typed bags. Count
a row containing zero or NULL as nonempty. Only those agreements are eligible.
Use the E13 masked reviewer M and E14 question (Q) and draft (C) sampling plans
at six tables and 24 columns. F keeps C only on equal field sets. Reuse an
identical prompt within a history and the result of identical SQL. A failed
probe yields unavailable evidence. A failed revision falls back to the first
answer. Unavailable references score all actions zero. Use E13's execution
limits. Freeze both models' outputs before scoring against the reserved SQL.

For each model separately, report N, E, D, s, L, U, L-U, the first strict
expectation crossing and the 5% single-batch nondegradation threshold. Report
failure to cross explicitly. Primary prediction is L>U for each model.
Report uncertainty by resampling database IDs with replacement, paired within
each model (4,000 draws, seed 20261227, descriptive percentile intervals).
Also evaluate transfer of the discovery K-star/N and K95/N fractions by rounding
up, without refitting the thresholds. Report negative results.

## Secondary comparisons

At K=e, start with immediate return. Keep reviewer Q identical across methods.
Compare empty-first to uniform, descending token-set Jaccard distance of the
two SQL drafts, descending total SQL token count, and a random forest regressing
the paired correctness change Q-I (200 trees, minimum leaf 10, all features,
bootstrap, seed 11). The forest sees emptiness, row count, width, draft lengths,
overlap, joins, predicates, question and schema lengths and draft count.
Train per model on discovery BIRD for reserved BIRD. On discovery panels use
leave-one-database-out fits within panel and model. Average ties uniformly.
No label from a target database enters its scores. These are comparison rules,
not implementations of other papers' full agents. Compare M, Q, F and C on
the same e histories. Compare to all-Q and count logical SQL and model tokens.
Keep E14's censored references at zero. Report any difference in winners.

Stress the discovery histories, holding the first executions, M, reviewer
and decoding fixed. At 1x4, 2x8, 4x12 and 6x24 table-by-column caps measure
D, L, U and L-U for both models and panels. Use the existing 6x24 traces.
Only Q on E and C,Q on changed field sets are needed for these targets.
Reuse identical reviewed prompts within history across budgets. No global
monotonicity is assumed. Also isolate databases exceeding 6x24, measure
the loss of removing all draft influence, and reweight legitimate empty
answers at fixed conditional repair and harm rates. Retain the original
field restriction as the primary comparison.

Estimate actual SQLite probe costs on discovery histories using timed,
read-only replay and VM progress counters, separate from model tokens and
batch inference times. Do not equate statement counts to latency.
