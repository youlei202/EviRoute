# EviRoute

## When Should a Data Agent Investigate Further? Policy Improvements under a SQL Review Budget

Two SQL drafts can agree because both missed the same stored value. If only
some requests can be reviewed, which answers should a data agent reopen?
We study a policy that gives empty agreements priority and a second rule
that limits when the drafts can change the fields sampled from the database.

Run the complete offline reproduction from the repository root with Python
3.12 and its standard library.

```bash
python3 -B paper/reproduce.py
```

The command checks the input hashes, recomputes all ten tables and the
values plotted in five figures, and verifies all 4,725 quota points. The
records cover 4,195 requests across 95 BIRD and Spider databases. Of the
8,390 request and model pairs, 4,721 have two successful drafts with equal
output widths and identical bags of typed rows. The analysis replays these
recorded decisions without model calls or new SQL executions.

| Workload | Model | Agreements | Minimum gain L | Maximum loss U | First quota K∗ |
| --- | --- | ---: | ---: | ---: | ---: |
| BIRD | Qwen3-32B | 1,152 | 34 | 2 | 83 |
| BIRD | Gemma 4 31B IT | 1,239 | 21 | 0 | 73 |
| Spider | Qwen3-32B | 1,406 | 35 | 0 | 81 |
| Spider | Gemma 4 31B IT | 924 | 24 | 0 | 21 |

Under the four-statement cap, **L** counts the minimum additional correct
answers from showing examples on empty agreements over any policy that
stops or reviews without seeing new observations. **U** counts the most
correct answers a policy can lose when draft SQL can reorder fields but
cannot change the set selected from the request and schema. With a batch
limit, **K∗** is the first review quota where the minimum expected gain
exceeds the maximum loss. This inequality holds at every larger quota.

- [Policy rules and quota scan](theory/transfer.py) · [Algorithm guide](theory/README.md)
- [Reproduction and paper index](paper/README.md) · [Input format](paper/DATA.md)
- [Bounds and exact quotas](theory/results) · [SQL and token costs](policy_costs.csv)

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
