# Replication on reserved databases and field budgets

[PLAN.md](PLAN.md) and [protocol.sha256](protocol.sha256) were frozen in
commit `ad77b95` before generating the new BIRD predictions. The primary
test asks whether L exceeds U separately for each model with six tables
and 24 columns per table. The draft and review prompts, policy definitions,
comparison rules and model pins precede scoring. The discovery comparisons
are retrospective. The new databases come from a public training split.
A held-out database can still have appeared during model pretraining.

## Offline verification

Run from the root of the repository with Python 3.12 and assertions enabled.

```bash
python3 -BS studies/repair_e15/verify.py
python3 -BS theory/test_risk.py
python3 -BS paper/reproduce.py
```

[verify.py](verify.py) checks the split and file hashes, then rebuilds all
13 CSVs in a temporary directory. To keep them, pass `--output revision`
with an unused directory name. [evaluate.py](evaluate.py) uses the recorded
outcomes and per-probe measurements. [reference.py](reference.py) verifies
the reference selection and computes sensitivity to reference changes.

## Reading the results

| File in [results](results) | Interpretation |
| --- | --- |
| [screen](results/screen.csv) | Requests, distinct pairs, successful pairs, agreements, empty agreements and missing references. Each model sees the same requests. |
| [margin](results/margin.csv) | Per-request L, U and L − U. The wider restriction removes the influence of drafts on both field choice and display order. A blank Kstar means that no quota gives a strict crossing. |
| [risk](results/risk.csv) | Exact expected-gain crossing, worst single-batch regression probability and first persistent 5% threshold. The joint quota is the larger threshold. |
| [transfer](results/transfer.csv) | Applying the discovery quota fractions to the corresponding new BIRD batch, rounding up. Probabilities range over the allocation draw for the worst allowed old schedule. |
| [selection](results/selection.csv) | Net hits relative to stopping. Uniform, longest, distance, forest and E all use Q on exactly e agreements. M, F, C and joint change the input at the same e positions. All and none use N and zero reviews. |
| [paired](results/paired.csv) | Empty priority versus the learned selector, and Q versus M on E. Intervals resample databases with fixed allocations. |
| [checks](results/checks.csv) | Exploratory comparison of the richer literal and join input on E and all agreements in discovery. The replication adds this input on E only, after primary scoring. |
| [caps](results/caps.csv) | Four field budgets on the discovery agreements. A negative margin precludes a strict crossing for the two guarantees. |
| [large](results/large.csv) | Agreements in the 30 discovery databases whose schemas exceed the original limits. |
| [mixture](results/mixture.csv) | Break-even fraction of correct empties at fixed conditional repair and harm rates, measured against I or the better of I and M. Blanks indicate a missing conditional rate. |
| [probe](results/probe.csv) | Rows fetched, SQLite progress callbacks and summed per-probe median times in milliseconds. One warm-up and three timed executions per probe in memory-backed files. Timing includes fetching and fingerprinting, and excludes the model, planning and replacement SQL. |
| [reference](results/reference.csv) | Sensitivity to potential problems in the original labels. The lower bound allows every history its own adversarial replacement, then groups the maximum damage by shared key. |
| [joint_lookups](results/joint_lookups.csv) | Distinct reference keys needed for all four discovery margins under each field restriction. |

The primary margins on the 14 new databases are 20 and 12 answers.
Extending the restriction to display order gives −7 and −1. A learned
selector using the same reviewer ties empty priority on Qwen and gains
one more hit on Gemma. Neither transferred quota fraction meets its
criterion. Thresholds computed from the replication labels describe
the recorded batches. They cannot certify future ones.

## What the archive contains

The first four groups use [discovery histories](../../paper/data).
The [reserved manifest](data/reserved_manifest.json) lists 1,829 source
indices and the hashes of 14 database snapshots. The original
[BIRD manifest](../repair_e13/bird/manifest.json) names the reserved
databases. [pre_score.json](data/pre_score.json) records the sealed
predictions, split, protocol, features and forest predictions before
reading the reserved labels. [gpu.json](data/gpu.json) records the GPU
shard receipts. The supplementary holdchecks run follows scoring and has
separate hashes. Hashes check consistency. They do not independently
timestamp the study.

- `reserved_*.jsonl.gz` stores one record per question with the first
  two candidates and their widths and row counts. Positive bag labels
  have request-local scope. Null indicates unavailability. Agreement
  records include the field-change indicator and the delivered bag,
  logical SQL count and charged tokens per action.
- `bird_*.jsonl.gz` and `spider_*.jsonl.gz` pair an agreement ID with a
  map from cap to [changed fields, Q hit, C hit, failed probes]. The
  smaller caps need Q on E and Q and C on D. An omitted hit has zero
  coefficient in both targets. All original 6×24 outcomes are checked.
- `checks_*.jsonl.gz` records the request, joint hit, SQL count, tokens,
  probe failure and numbers of sample, literal and join checks for
  each reserved empty agreement.
- `features.jsonl.gz` and `forest.jsonl.gz` use the key [panel, model,
  database, request]. The features are the empty flag, row count,
  width, both SQL lengths, symmetric difference and union sizes of
  SQL token sets, join and predicate counts, question and schema
  lengths and number of drafts. The forest target is Q's hit minus I's.
- [lookups.csv](data/lookups.csv) records a second execution for all 157
  active reference keys. The row cap prevents one answer. A Codex-assisted
  reading flagged 20 possible issues in [flags.csv](data/flags.csv).
  An initial pass found 18. Reading the additional wordings added groups
  729 and 1041 on Spider. Excluding 18 gives margins 32, 21, 36 and 26.
  Excluding all 20 gives 32, 21, 34 and 25. This review is exploratory
  and has no independent human adjudication. Every
  original label remains in the primary estimates. [collation.csv](data/collation.csv)
  records the separate SQLite NOCASE check for 20 Spider reference groups.
- `probe.csv.gz` contains three measured times in nanoseconds per history
  and the number of sample rows returned. A callback is 10,000 virtual
  machine instructions. Callback counts have that granularity.

## Refitting the learned comparison

The offline check consumes the sealed scores. A refit uses Python 3.12,
scikit-learn 1.6.1, NumPy 2.5.5 and SciPy 1.18.1. From the repository root
in that environment, the following commands reproduce the scores.

```bash
study=studies/repair_e15
scratch=$(mktemp -d)
cp "$study/data/features.jsonl.gz" "$scratch/"
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python3 -B "$study/rank.py" "$scratch" 8
cmp "$scratch/forest.jsonl.gz" "$study/data/forest.jsonl.gz"
```

[rank.py](rank.py) fits a separate forest within each model and panel.
Discovery uses leave-one-database-out training. For reserved BIRD it
uses only discovery BIRD agreements. Qwen has agreements in 54 of 55
discovery databases and Gemma in all 55. Scores use 12 decimal places.
Selection averages all ties at the quota boundary.

## Recollecting decisions with the private working files

The [study source map](../../paper/SOURCES.md) identifies the original
source data, model pins and execution code. Raw SQL-bearing shards,
database values, weights and complete prompts are outside this portable
package. The scripts below document the data flow for a separate run
directory with those dependencies. Set `PYTHONHASHSEED=0`. Collection
used Python 3.12, SQLite 3.46.1 and SQLGlot 30.37.0. The earlier discovery
runs used SQLGlot 30.41.0. [Rebuilding the inputs](replay_inputs.py)
with the earlier parser reproduced all 15,199 newly generated review
prompts byte for byte. In the [second run](data/replay.csv) two timed-out
drafts finished and the time-dependent request 1085 returned changed
elapsed times for both models. The agreement sets, plans and probe
fingerprints matched. We kept the first run for scoring.

1. [datasets.py](datasets.py) reads the original source files and rebuilds
   the bird, spider and reserved panels. It checks the source indices,
   snapshots and original manifests.
2. Run the pinned [Qwen](../repair_e13/qwen_infer.py) and
   [Gemma](../repair_e13/infer.py) generators on holddraft. Each stage
   uses one shard for Qwen and four for Gemma, vLLM 0.26.0, B200 GPUs,
   BF16, greedy decoding and seed 11. [collect.py](collect.py) takes the
   work directory, panel, model, phase and worker count. Phase prepare
   builds inputs for holdreview, birdsweep or spidersweep. Phase finish
   checks the returned shards and executes new SQL. Discovery requires
   the prior prefix, mapping, decision and reference archives.
3. [rank.py](rank.py) accepts the raw work directory as an optional
   third argument to rebuild the features. [release.py](release.py)
   seals both models' predictions before scoring the reserved panel.
   It writes anonymized decision records. [cost.py](cost.py) measures
   warm probe costs on all eligible histories.
4. [recheck.py](recheck.py) and [collation.py](collation.py) replay the
   references. [checks.py](checks.py) prepares and scores the separate
   holdchecks run. No supplementary run replaces a primary decision.
