# Earlier EviRoute studies

For the current paper and its supplementary material, see the
[budget amplification experiments](README.md). This page preserves the
earlier field-budget and diagnostic search experiments.

## Can a Data Agent Compensate for Narrower Probes with More SQL Reviews?

Two SQL drafts agree. Should the agent reopen the answer and inspect sample
values? We give priority to requests where both results are empty. A field
budget limits the tables and columns sampled per probe. A review quota
limits the number of requests reopened in the batch.

We hold the required gain in correct answers fixed across widths. Against
an old schedule that always stops this fixes the absolute score. Against
all schedules that stop or review without new observations we require
the same gain relative to each. In either case we find the first quota
that meets a 95% reliability target there and at each larger quota.

### Reproduce the results offline

Run these commands from the repository root with Python 3.12 and its
standard library. They use the recorded outcomes without database access,
model calls or training.

```bash
python3.12 -BS paper/reproduce.py
python3.12 -BS paper/test_evidence.py
```

The [paper index](paper/README.md) maps nine tables and six figures to
their sources. The [algorithm guide](theory/README.md) includes examples
of the allocation rule, the linear scan and the exact risk calculation.

### How many reviews suffice?

On Spider with Qwen3-32B, 125 of 1,406 agreements return no rows.
A larger quota first permits more reviews with examples. Once all 125
are covered, extra slots can retain earlier reviews on other requests.

The [fixed-target sweep](studies/repair_e17/README.md) gives these
quotas for a gain of at least c answers against every old schedule.

| Tables × columns per table | c = 1 | c = 17 | c = 25 | c = 30 |
| --- | ---: | ---: | ---: | ---: |
| 1 × 4 | 204 | None | None | None |
| 2 × 8 | 115 | 560 | None | None |
| 4 × 12 | 93 | 123 | 264 | 748 |
| 6 × 24 | 92 | 121 | 231 | 560 |

At 2 × 8, gains of up to seven can be guaranteed by showing examples
alone. Gains of eight through 22 require capacity for old reviews.
Above 22 no quota gives the uniform guarantee. At 560 slots the agent
shows 125 sets of examples and can retain up to 435 old reviews.

For a service that always stops, the starting score is 1,030. To reach
1,067 correct answers, the widest probe needs 92 slots and 2 × 8 needs
115. At 125 slots the two probes reach 1,086 and 1,073 respectively.
Additional capacity leaves both scores unchanged.

### How does access compare with the choice of fields?

A separate comparison asks whether the gain from examples exceeds
the largest loss from restricting the drafts' field choices. Its
target U + 1 changes with width. In this example the strict quotas of
92 and 560 correspond to different targets, one and 17 respectively.

| Tables × columns per table | Minimum gain L | Maximum loss U | First mean crossing K∗ | Nonloss K95 | Strict K⁺95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 × 4 | 12 | 21 | None | 182 | None |
| 2 × 8 | 22 | 16 | 282 | 112 | 560 |
| 4 × 12 | 34 | 6 | 96 | 91 | 105 |
| 6 × 24 | 35 | 0 | 81 | 90 | 92 |

L and U are the bounds at full quota. K∗ compares the minimum expected
gain and maximum loss under a shared quota. K95 allows ties with the old
schedule. K⁺95 requires a gain strictly larger than the loss bound.
Each 95% threshold applies to every old schedule, separately at that quota
and each larger one. Probability comes from the allocation draws on
fixed scored histories. A strict threshold exists exactly when L > U.

At 2 × 8 the minimum probability of strict success is just 40.44% at 282
slots. It reaches 95% at 560. At 1 × 4 it is zero at every quota. See the
[full curve](studies/repair_e16/results/example.csv) for 2 × 8 and
[all 18 comparisons](studies/repair_e16/results/caps.csv).

### What changes with the workload?

The discovery set has 4,195 requests on 95 BIRD and Spider databases.
The [frozen replication](studies/repair_e15/PLAN.md) adds all 1,829
requests from 14 previously reserved BIRD databases. Both models attempt
each request. Eligibility requires two distinct drafts returning equal
widths and identical typed bags of rows.

At the original budget of 6 tables and 24 columns per table, the
strict thresholds change when the old scheduler is specified.

| Batch | Model | Agreements | K⁺95, any schedule | K⁺95, stop | K⁺95, learned masked review |
| --- | --- | ---: | ---: | ---: | ---: |
| BIRD | Qwen3-32B | 1,152 | 89 | 13 | 13 |
| BIRD | Gemma 4 31B IT | 1,239 | 83 | 5 | 17 |
| Spider | Qwen3-32B | 1,406 | 92 | 6 | 6 |
| Spider | Gemma 4 31B IT | 924 | 32 | 8 | 8 |
| Reserved BIRD | Qwen3-32B | 1,060 | 107 | 32 | 32 |
| Reserved BIRD | Gemma 4 31B IT | 864 | 163 | 12 | 12 |

The original prediction L > U held on both reserved batches. Transferring
the original BIRD quota fractions failed to control risk. The new strict
thresholds and [specified schedulers](studies/repair_e16/results/incumbent.csv)
are retrospective analyses of the same records. The learned scheduler
uses discovery data only for its reserved predictions.

With the same reviewer and 365 slots, empty priority gains 155 answers
on discovery and a learned selector gains 145. With 169 slots on reserved
BIRD they gain 51 and 52. This selector predicts the value of showing
examples. The learned scheduler above predicts the value of masked review.

- [Study sources](paper/SOURCES.md) · [Record format](paper/DATA.md)
- [Frozen replication and stress tests](studies/repair_e15/README.md)
- [Common targets and absolute scores](studies/repair_e17/README.md) · [Results](studies/repair_e17/results)
- [Two budgets and fixed schedules](studies/repair_e16/README.md) · [Results](studies/repair_e16/results)

The remaining sections describe the earlier routing experiments.

## Budget-constrained diagnostic search with routing observations

A payment alert says that an invoice was overpaid. The duplicate payment could be in any of five ledger partitions, and inspecting all five costs more than the primary budget. A cheaper summary can change which partition is most promising. It cannot supply the payment ID needed to verify the diagnosis. **EviRoute studies when it pays to read such a routing observation before committing the remaining budget to a query.**

In the controlled reconciliation experiment, the summary-guided policy verified **124 of 256** held-out cases (48.44%). The best fixed plan verified **57 of 256** (22.27%). Both spent three units on every case. The **26.17 percentage point gain** measures the value of letting the purchased observation change the search location in this setting. [Paired cases](results/primary_pairs.csv)

## How one observation changes the search

| Purchase | Price | What the agent learns |
| --- | ---: | --- |
| Read the stored reconciliation summary | 1 | Net paid minus invoiced amount for each partition, recorded to the cent |
| Inspect one ledger partition | 2 | Payment IDs that appear more than once in that partition |

Every case starts with the same alert and contains one duplicated payment. Ordinary partial payments can offset the excess in a partition's net balance. The adaptive policy ranks partitions by net balance and inspects as many of the highest-ranked partitions as the remaining budget allows. A fixed plan can use all intake information and batch any affordable inspections, but commits the targets before seeing any purchased result. Both policies must retrieve the duplicate record and report the correct partition and payment ID.

At the three-unit cap, the best fixed choice across the entire holdout set was Canada (CA). Consider cases `310000` and `310001`. The fixed plan inspected CA in both. The summary led the adaptive policy to the US in the first case and to CA in the second. Both adaptive inspections retrieved the duplicate. Across the holdout set, only the adaptive policy succeeded on 102 cases and only the fixed plan succeeded on 35. [Case-by-case choices](results/primary_pairs.csv)

## Where the gain changes

| Per-case cap | Best fixed plan | Summary-guided policy | Best gain when adaptivity is allowed |
| ---: | ---: | ---: | ---: |
| 2 | 22.27% | 0.00% | 0.00 pp |
| 3 | 22.27% | 48.44% | 26.17 pp |
| 4 | 44.14% | 48.44% | 4.30 pp |
| 5 | 44.14% | 67.58% | 23.44 pp |
| 7 | 64.06% | 81.64% | 17.58 pp |
| 10 | 100.00% | 91.02% | 0.00 pp |

The last column allows a policy to skip the summary and use the best fixed plan. At cap 2 the agent can afford one inspection, but cannot buy both the summary and an inspection. At cap 4 a fixed plan can inspect two partitions while the summary-guided policy can still afford only one. At cap 10 a fixed plan can inspect all five. The best fixed result at each cap comes from enumerating affordable partition choices on the holdout set. The CSV also gives the score of the fixed plan selected on discovery cases alone. [Complete budget sweep](results/budget_sweep.csv)

Timing and information content matter separately. If both policies receive the coarse summary **at intake**, a plan can commit to the same target as the adaptive policy at cap 3. If the **purchased summary** reports overpayment counts by partition, it routes all 256 cases correctly at that cap. The ledger inspection still supplies the exact payment ID. [Control results](results/budget_sweep.csv)

The benchmark contains 128 discovery cases and 256 held-out cases generated with disjoint seed ranges from a synthetic DuckDB warehouse. Prices are experimental units. The accompanying DataTrace sanity check illustrates a different situation. A single fixed query reads the JOIN condition and distinguishes the two original alert causes. [Original alert pair](data/original_alert_pair.json) · [DataTrace warehouse](https://github.com/HKUSTDial/datatrace/blob/48a89e59b4aeef5a01d5ed68c1a1b4d4dc84a411/src/pilot/project_warehouse.py)

## Reproduce the results

Run from the repository root with Python 3.10 or later. The replay uses the standard library.

```bash
python3 -m evidence_acquisition verify
python3 -m evidence_acquisition report --results /tmp/evidence-acquisition-results
```

To rebuild both observation banks and the original alert pair with the pinned DataTrace fixture, use Python 3.12 and `uv`.

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-generate.txt
uv pip install --python .venv/bin/python --no-deps \
  'datatrace @ git+https://github.com/HKUSTDial/datatrace.git@48a89e59b4aeef5a01d5ed68c1a1b4d4dc84a411'
evidence_output=$(mktemp -d)
.venv/bin/python -m evidence_acquisition generate --output "$evidence_output"
diff -r data "$evidence_output"
python3 -m evidence_acquisition verify --data "$evidence_output"
```

The [research brief](RESEARCH_BRIEF.md) specifies how to test the same search problem on a metered ledger.
