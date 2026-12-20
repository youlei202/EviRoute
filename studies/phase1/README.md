# Phase 1 diagnostic experiments

These scripts separate three questions. Does seeing a paid preview improve the next
query? Does buying that preview beat direct verification? Can a plan submitted at
intake obtain the same evidence within budget?

Run the commands below from the repository root. Keep Python assertions enabled.

## Local checks

The ledger replay and finite examples use the standard library. The independent
recursion checks 306 combinations of signal accuracy, audit success and availability
of a server-side conditional query.

```bash
python3 -B -m evidence_acquisition verify
python3 -B studies/phase1/replay/routing_check.py .
python3 -B studies/phase1/theory/verify_witness.py
python3 -B studies/phase1/theory/supervisor-check.py
```

The additional DuckDB replay reads two fixtures from commit `0dea55d` on
`origin/codex/vldb-v2-20261219`. Fetch that branch if the commit is missing in a
single-branch clone.

```bash
uv run --no-project --python 3.12 --with duckdb==1.4.3 python -B studies/phase1/replay/research_cases.py
uv run --no-project --python 3.12 --with duckdb==1.4.3 python -B studies/phase1/supervisor-datatrace.py
```

## Rebuild the public-data experiments

The following commands fetch pinned public inputs, verify hashes and generate
local results in a scratch directory. The measurements count SQLite progress
callbacks. The original run used Python 3.12.12 and SQLite 3.46.1. Different
SQLite builds or query plans can change the measured cost. The CleanBench
reference service is simulated from published corrections.

```bash
run=$(mktemp -d)
cp -R studies/phase1/. "$run/"
cp data/holdout.jsonl "$run/behavior/"
python3 -B "$run/research/cases.py"
python3 -B "$run/research/plans.py"
python3 -B "$run/research/crosscheck.py" --localcases "$run/sim.jsonl"
python3 -B "$run/research/sensitivity.py"
python3 -B "$run/research/historic.py"
python3 -B "$run/behavior/calibrate.py"
python3 -B "$run/supervisor-extrema.py"
python3 -B "$run/supervisor-cleanbench.py"
```

## Audit recorded model decisions

The repository contains the study code. The original model responses, run logs,
weights and source tables remain separate. For a full audit, set `archive` to the
extracted results directory containing `SHA256SUMS`, `behavior/` and `research/`.
The verifier runs this checkout's code in a temporary directory.

```bash
archive="$HOME/Downloads/EviRoute-Phase1-必要性验证"
python3 -B studies/phase1/verify.py --archive "$archive"
python3 -B studies/phase1/verify.py --archive "$archive" --sources --duckdb
```

The first command replays recorded actions offline. The second also rebuilds
source records, query costs, external prompts and the DuckDB control. Neither
command requires model weights. For new inference, see the pinned versions in
[`behavior/backend.py`](behavior/backend.py) and the entry points
[`trials.py`](behavior/trials.py), [`probe.py`](behavior/probe.py),
[`external.py`](behavior/external.py) and [`opening.py`](behavior/opening.py).
Use fresh output directories to avoid reusing cached answers.
