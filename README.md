# EviRoute

## When Should a Data Agent Investigate Further? Policy Improvements under a SQL Review Budget

Two SQL drafts can agree on the wrong answer. Which agreements should a
data agent reopen, and how many reviews can it afford to displace?
We analyze two changes to an existing policy. One prioritizes agreements
on zero rows for review with database examples. The other restricts when
the SQL drafts can change the fields sampled for review.

Run the offline reproduction from the repository root with Python 3.12
and its standard library.

```bash
python3 -B paper/reproduce.py
python3 -B paper/test_evidence.py
```

The first command verifies the input manifests, reconstructs the nine
tables and five figures, and tests both quota algorithms. The package
contains recorded model decisions and probe measurements. The offline
checks use no network, SQL executions, training jobs or model calls.

## Results

The discovery set has 4,195 requests on 95 BIRD and Spider databases.
The [frozen replication](studies/repair_e15/PLAN.md) adds all 1,829
requests from 14 previously reserved BIRD databases. Both models attempt
each request. Eligibility requires two distinct drafts returning equal
widths and identical typed bags of rows.

| Panel | Model | Agreements | Minimum gain L | Maximum loss U | First strict crossing K∗ | First persistent K95 | Both |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| BIRD | Qwen3-32B | 1,152 | 34 | 2 | 83 | 83 | 83 |
| BIRD | Gemma 4 31B IT | 1,239 | 21 | 0 | 73 | 77 | 77 |
| Spider | Qwen3-32B | 1,406 | 35 | 0 | 81 | 90 | 90 |
| Spider | Gemma 4 31B IT | 924 | 24 | 0 | 21 | 30 | 30 |
| Reserved BIRD | Qwen3-32B | 1,060 | 27 | 7 | 102 | 90 | 102 |
| Reserved BIRD | Gemma 4 31B IT | 864 | 12 | 0 | 109 | 145 | 145 |

**L** is the least gain from providing examples on empty agreements
over any policy that stops or reviews without new observations.
**U** is the most a policy can lose when the drafts can reorder the
same sampled fields but cannot change the field set. Under a shared
review limit, **K∗** is the first quota where the minimum expected
gain exceeds the maximum loss. **K95** bounds the worst probability of
losing to the original schedule by 5% at that quota and every larger
quota. Only review allocation is random. Both numbers use scored histories.

With a fixed reviewer, 365 reviews of empty agreements recover 155 of the
176 net additional correct answers from reviewing all 4,721 discovery
agreements. A learned selector recovers 145. The selectors recover 51
and 52, respectively, in the replication. The two original BIRD quota
fractions fail both transfer tests. Restricting the probe to one table
and four columns makes L − U negative in every discovery group.

- [Algorithm guide](theory/README.md) · [Expected gain](theory/transfer.py) · [Exact loss probability](theory/risk.py)
- [Paper index](paper/README.md) · [Record format](paper/DATA.md)
- [Replication and stress tests](studies/repair_e15/README.md) · [Results](studies/repair_e15/results)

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
