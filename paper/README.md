# Recorded histories and earlier SQL review experiments

The [current paper](../README.md) reuses the recorded outcomes in this
directory. The instructions below reproduce the earlier study, *Can a
Data Agent Compensate for Narrower Probes with More SQL Reviews?*
Table and figure numbers on this page refer to that study.

Hongrun Ren, Yun Xiong, Haixu Xiong, Yangyong Zhu, and Lei You

## Reproduce the earlier study

Use Python 3.12 with assertions enabled in the repository root. The standard
library suffices. The analysis runs offline and leaves the checkout unchanged.

```bash
python3 -B paper/reproduce.py
python3 -B paper/test_evidence.py
```

The first command verifies [input hashes](inputs.sha256), rebuilds the
comparison and policy results, and checks 388 data cells in the nine
[table bodies](table_rows.tex) plus the numbers in all six [figures](figures).
It also checks the quota algorithm against exhaustive schedules and every
point on the recorded discovery curves. It rebuilds the held-out results,
checks 79,365 regression risks and 652,795 strict comparisons on small
batches, then checks the 18 combinations of workloads and field budgets.
For the 16 discovery settings it tests every target from 0 to 56 against
both comparators.
It checks both new figures against the [generated coordinates](budget_figures.py). The second runs unit tests for agreement,
scoring and prompt reuse.

To keep the regenerated CSVs, choose a new directory. It will contain the
original comparison files, `policy_costs.csv` and the `theory/`, `revision/`, `two_budgets/` and `common_targets/` subdirectories.

```bash
python3 -B paper/reproduce.py --output reproduced
```

With a separate LaTeX checkout, `python3 -B check_tables.py /path/to/paper`
checks the table data in its `sections/*.tex` files directly.

## Read the two budget figures

[Figure 1](figures/success.tex) holds the target at 17 extra hits on
Spider with Qwen. The [curves](../studies/repair_e17/results/curves.csv)
record success percentages at all quotas. The figure displays quotas 60
through 620 for the 6 × 24 and 2 × 8 probes.

[Figure 3](figures/budgets.tex) uses [fixed targets](../studies/repair_e17/results/targets.csv)
and the [original comparisons](../studies/repair_e16/results/caps.csv).
The bars distinguish gains attainable by giving examples, those that
require retaining old calls and those no quota can guarantee. The first
four rows hold c constant across widths. The bottom rows show the original
mean crossing, nonloss and strict field comparisons. The two reserved
batches only have the original field budget. The [E17 guide](../studies/repair_e17/README.md)
explains the absolute-score comparison and the independent counting check.
Running
`python3.12 -BS paper/budget_figures.py` checks both sets of drawing coordinates.
Use `--output` with a separate directory to export the two TeX data files.

## Follow one comparison

The two-query branch uses the first two distinct unmodified drafts. Of
8,390 request and model pairs, 4,721 pass the agreement test. For example,
Gemma has 924 agreements on Spider. Reviewing the 73 empty agreements using
Q and stopping elsewhere gives 760 correct answers. Reviewing all 924 with C
gives 748. The mean costs are 628 and 2,855 tokens, respectively.
[Policy costs](../policy_costs.csv) include the initial draft call.

| Action | Decision |
| --- | --- |
| I | Return the first answer. |
| M | Review with earlier feedback and hide new observations. The recorded probe still incurs cost. |
| Q | Show examples selected using the request, business context and schema. |
| C | Also let the planner use the draft SQL to select and order the fields. |
| F | Use C when Q and C select identical sets of fields. Use Q otherwise. |
| B | For the ordering comparison, display C's actual sampled cells in Q's order. |

The reviewer sees the executed SQL under every review action. On Spider
with Gemma, Q and C differ in field choice on 14 agreements, all already
correct under Q. Restricting C to F costs zero here. On the other
agreements, F preserves C's ordering. See the [algorithm guide](../theory/README.md)
for the two policy changes and their distinct comparison classes.

## Paper index

Filenames retain the numbering from the component studies. Use this index
for the current manuscript. The [comparison code](tables.py) and [policy
code](../theory/transfer.py) use the same four discovery [input files](data).
The [replication](../studies/repair_e15/README.md) adds the reserved
workload, field budgets, learned scores, timings and reference checks.

| Item | Quantity | Recomputed data |
| --- | --- | --- |
| Table 1 | Agreement screening | [Eligibility](results/table2_eligibility.csv) |
| Table 2 | Sharp bounds and margin sensitivity | [Agreement](../theory/results/agreement.csv) · [Sensitivity](../theory/results/sensitivity.csv) · [Win and loss counts](../policy_costs.csv) |
| Table 3 | Field counts, margins and changes between endpoints | [Field caps](../studies/repair_e15/results/caps.csv) · [Paired contrasts](../studies/repair_e16/results/contrast.csv) · [Omitting one database](../studies/repair_e16/results/sensitivity.csv) |
| Table 4 | Quotas for all schedules and specified schedules | [Risk](../studies/repair_e15/results/risk.csv) · [Strict thresholds](../studies/repair_e16/results/caps.csv) · [Old schedules](../studies/repair_e16/results/incumbent.csv) · [Transfer](../studies/repair_e16/results/transfer.csv) |
| Table 5 | Equal quotas and fixed reviewer inputs | [Allocation](../studies/repair_e15/results/selection.csv) · [Paired intervals](../studies/repair_e15/results/paired.csv) |
| Table 6 | Shared errors and recoveries | [Errors](results/table4_shared_errors.csv) |
| Table 7 | Actions on the same histories | [Comparisons](results/table3_agreement.csv) · [F](../theory/results/agreement.csv) |
| Table 8 | Two wordings of the rentals request | [Rentals](results/table1_rentals.csv) |
| Table 9 | Minimum reference lookups for the original margins | [Audit](../theory/results/audit.csv) |
| Supplement | Probe costs, reference checks and empty answers | [Probes](../studies/repair_e15/results/probe.csv) · [Lookups](../studies/repair_e15/results/reference.csv) · [Mixture](../studies/repair_e15/results/mixture.csv) |
| Figure 1 | Probability of gaining at least 17 answers | [All quotas](../studies/repair_e17/results/curves.csv) · [TikZ](figures/success.tex) |
| Figure 2 | BIRD with Qwen, two correctness matrices | [Counts](../policy_costs.csv) · [TikZ](figures/policy.tex) |
| Figure 3 | Two cutoffs and seven quotas per field budget | [Fixed targets](../studies/repair_e17/results/targets.csv) · [Other comparisons](../studies/repair_e16/results/caps.csv) · [TikZ](figures/budgets.tex) |
| Figure 4 | Nonempty agreements | [Comparisons](results/figure2_nonempty.csv) · [TikZ](figures/nonempty.tex) |
| Figure 5 | Spider with Gemma, paired changes | [Comparisons](results/figure1_paired.csv) · [TikZ](figures/paired.tex) |
| Figure 6 | Examples and planning on the full workloads | [Comparisons](results/figure3_workloads.csv) · [TikZ](figures/workloads.tex) |

The earlier [expectation curves](figures/quotas.tex) remain available
with their [source data](../theory/results/curve.csv) as a supplementary check.

Figure 6 uses the `main` branch, which starts with a
repair pass on all 2,048 BIRD and 2,147 Spider requests per model.
The prefix `safe_` applies shared guards. The `joint` and `selective`
entries in this branch also use the guards. The paired intervals resample
databases with 4,000 draws and seed 20261227. Figure 6(a) uses 95%
intervals without guards. Figure 6(b) uses 98.75% intervals with guards
for the four planned comparisons. All four of these intervals include zero.

Supporting files cover [schema size](results/schema_size.csv),
[fixed drafts](results/fixed_drafts.csv), [repeatability](results/repeatability.csv),
[overlap](results/overlap.csv), [sensitivity](results/sensitivity.csv),
[resource use](results/full_costs.csv) and the [supplementary paired average](results/paired_average.csv).

## Run the intermediate control on a small example

The optional example calls the same `reorder` function used for the paper.
It changes table and column order while preserving rows, column identities
and nulls. The original planner imports SQLGlot. Install it only for this
example or work with the planner in an existing environment.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install sqlglot==30.41.0
.venv/bin/python -B paper/reorder_example.py
```

## Scope of the release

The included records support offline analysis of frozen decisions.
They contain request-local answer identifiers, execution counts, visibility
comparisons and cost measurements. [The data dictionary](DATA.md) describes
which observations were recorded and which conclusions are recomputed.
The [original study code](SOURCES.md) includes key generation, sampling,
SQL execution and evaluation paths.

Full model inference and independent re-execution of the SQL require the
original data, models and working files. The repository excludes raw
predictions, database snapshots, probe values, full prompts, model weights
and cluster login details. Its local reproduction command makes no model
calls and executes no generated SQL.
