# Adaptive Evidence Acquisition for Data Agents

In a controlled payments reconciliation experiment, a two-step policy increased verified diagnosis from **22.27% to 48.44%** at the same per-case budget cap. It read a coarse reconciliation summary, then used the result to choose which ledger partition to inspect. The strongest fixed plan chose the best single partition across the entire holdout bank and could use every observation it bought. [Paired cases](results/primary_pairs.csv)

## The case

A warehouse reports that some invoices were overpaid. Each case contains one duplicated payment in one of five ledger partitions. The agent succeeds by reporting the partition and exact payment ID supported by a retrieved duplicate record. Ordinary partial payments make a partition's net balance an imperfect clue. The opening alert and the available partitions are the same for both policy classes.

| Evidence | Quote | Observation |
| --- | ---: | --- |
| Read the stored summary | 1 | Net paid minus invoiced amount for each partition, recorded to the cent |
| Inspect a ledger partition | 2 | Duplicate IDs found in that partition |

Fixed plans commit their entire inspection set before observing the case. They can batch any affordable set. The adaptive policy buys the summary, ranks the partitions by net balance, then buys a batch of the highest-ranked partitions that fit the remaining budget. Both use the same verifier. In the primary paired comparison, both plans spend three units on the summary and one partition. The fixed plan commits its partition before reading the summary. The budget sweep enumerates every affordable fixed inspection set. A blind randomized mix of such sets is bounded by the best set's success rate at the hard budget cap.

The 128 discovery cases and 256 holdout cases are generated with disjoint seed ranges from the synthetic DuckDB warehouse in DataTrace. The repository bundles the exact observations and computed reports. The evidence prices are experimental units. The original DataTrace warehouse sanity check has two causes that produce the same alert. A fixed read of the JOIN condition distinguishes both cause labels in that pair. The partition experiment studies direct retrieval of the duplicate record. [DataTrace warehouse](https://github.com/HKUSTDial/datatrace/blob/48a89e59b4aeef5a01d5ed68c1a1b4d4dc84a411/src/pilot/project_warehouse.py) · [Original alert pair](data/original_alert_pair.json)

## Budget sweep

These are exact success rates on the holdout bank. The class that allows adaptivity includes the fixed plans. The results file also reports the summary policy on its own, the fixed plan chosen using only discovery cases, and paired wins and losses.

| Per-case cap | Best fixed | Best with adaptivity allowed | Gain |
| ---: | ---: | ---: | ---: |
| 3 | 22.27% | 48.44% | **26.17 pp** |
| 4 | 44.14% | 48.44% | 4.30 pp |
| 5 | 44.14% | 67.58% | **23.44 pp** |
| 7 | 64.06% | 81.64% | 17.58 pp |
| 10 | 100.00% | 100.00% | 0.00 pp |

Giving both policies the coarse summary as starting information lets a plan pick the same partition at cap 3. A detailed summary that reports overpayment counts by partition leads to 256 correct verifications at that cap. At cap 10, a fixed scan can check all five partitions. These controls identify which parts of the evidence interface and cost schedule make branching valuable. [Complete sweep](results/budget_sweep.csv)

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

The English [research brief](RESEARCH_BRIEF.md) defines the follow-up experiment on metered data sources.
