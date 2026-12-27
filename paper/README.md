# What Does a Data Agent Gain from Further Investigation?

**Measuring the Value of Database Evidence in Text-to-SQL**

Hongrun Ren, Yun Xiong, Haixu Xiong, Yangyong Zhu, and Lei You

An agent has executed two different SQL queries and received the same result.
A new probe may supply useful values, but asking the model to review an
already correct answer also puts that answer at risk. The study measures
these effects separately.

## Reproduce the paper numbers

From the repository root, use Python 3.12 with assertions enabled. The
first command takes the four compressed inputs in [data](data), checks
their hashes, reconstructs the comparisons, and checks every output CSV
against [results](results). It also checks the plotted numeric values
against the three editable TikZ files. It writes only to a temporary
directory by default. No GPU, network, SQLite database or third-party
Python package is needed.

```bash
python3 -B paper/reproduce.py
python3 -B paper/test_evidence.py
```

To keep the regenerated CSVs, choose a new directory.

```bash
python3 -B paper/reproduce.py --output reproduced
```

The evaluations cover 2,048 requests from 55 BIRD databases and 2,147
requests from 40 Spider databases. Each request appears under both
Qwen3-32B (`32B`) and Gemma 4 31B IT (`Gemma31B`). The 8,390 full-workload
records also contain 4,721 eligible two-query histories. These histories
are observations on the same underlying requests.

## Follow one comparison

Start with the last row of [Table 3](results/table3_agreement.csv). On
924 Spider requests, Gemma answered 743 correctly under Q and 748 under
C. Of the 14 requests where the two plans chose different fields, all 14
were already correct under Q. Changing the fields recovered zero answers.
Reordering the values recovered ten answers and damaged five.

| Arm | Information given to the reviewer |
| --- | --- |
| I | Stop at the initial answer. |
| M | Review the executed SQL and prior feedback while hiding the new observations. The probe still incurs cost. |
| Q | Show examples selected from the request, business context and schema. |
| B | Keep C's actual sampled rows and fields, then render them under Q's ranking rule. |
| C | Let the sampler consult the candidates and present the examples in that order. |

Only the probe planner loses access to candidate SQL in Q. The reviewer
retains the same previous attempts. The controls branch from one history.
Their differences add in the order I, M, Q, B, C. Gains and losses must be
counted directly for each comparison.

The field substitution bound counts verifiable Q misses for which review
is eligible and the complete B and Q inputs differ. Identical inputs share
a frozen decision. The bound concerns the B minus Q comparison on these
requests. The observed four adjusted intervals for C minus Q all include zero.

## Paper index

[Table construction](tables.py) uses [eligibility and scoring](evidence.py)
and the original study functions. Counts retain full precision in the CSVs.
Differences and interval endpoints use percentage points. The paper's two
starting procedures have different denominators. The `pair` branch executes
the first two distinct unmodified drafts. The `main` branch starts from the
fixed repair pass on all requests. The prefix `safe_` applies shared guards
to that branch. For `main`, the `joint` and `selective` entries also include
the guards.

| Item | Recomputed quantities | Source or output |
| --- | --- | --- |
| Table 1 | Rental filters and returned row counts for Spider requests 1436 and 1437 | [CSV](results/table1_rentals.csv) |
| Table 2 | Screening and empty versus nonempty agreement | [CSV](results/table2_eligibility.csv) |
| Table 3 | Successes, paired gains and losses, field changes and eligible misses | [CSV](results/table3_agreement.csv) |
| Table 4 | Shared errors identified by the evaluator | [CSV](results/table4_shared_errors.csv) |
| Table 5 | Full workload with safeguards and field substitution bounds | [CSV](results/table5_samplers.csv) |
| Table 6 | Selective display against fixed examples and all checks | [CSV](results/table6_displays.csv) |
| Table 7 | SQL and model token counts per agreement | [CSV](results/table7_costs.csv) |
| Figure 1 | Five direct contrasts for Spider with Gemma | [CSV](results/figure1_paired.csv) · [TikZ](figures/paired.tex) |
| Figure 2 | C against M and I after nonempty agreement | [CSV](results/figure2_nonempty.csv) · [TikZ](figures/nonempty.tex) |
| Figure 3 | Effects of showing values and changing the sampler | [CSV](results/figure3_workloads.csv) · [TikZ](figures/workloads.tex) |

The plots use database-level paired percentile intervals with 4,000 draws
and seed 20261227. Figure 3(a) compares access to examples without guards
using 95% intervals. Figure 3(b) compares the two planners with guards and
98.75% intervals for the family of four tests. The CSVs list the confidence
level where applicable. The TikZ fragments are intended for inclusion in the
paper's LaTeX template.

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
