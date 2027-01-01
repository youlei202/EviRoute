# Study source map

The [main results](../README.md) link the current tables and figures to
their scripts. This page documents how the recorded histories were
generated, including the earlier studies that supplied those inputs.

The study directories retain their original names because imports,
protocols and checksum lists use those paths. The table below follows
one request in execution order.

| Stage | Implementation |
| --- | --- |
| Select requests and check input snapshots | [Source URLs and checksums](../studies/repair_e13/sources.json), [sampling](../studies/repair_e13/panels.py), [snapshot checks](../studies/repair_e14/restore.py) |
| Draft and review SQL | [Prompt templates](../studies/repair_e11c/prompt.py), [Qwen inference](../studies/repair_e13/qwen_infer.py), [Gemma inference](../studies/repair_e13/infer.py) |
| Check observable agreement | [Two-query interface](../studies/repair_e13/online.py), [execution and fallback](../studies/repair_e13/runtime.py) |
| Select fields and render example values | [Scoring, probe SQL and renderer](../studies/repair_e11c/investigate.py), [guard policy](../studies/repair_e11c/preserve.py) |
| Construct the intermediate review | [Question ranking and row permutation](../studies/repair_e14/prepare.py), [prompt checks](../studies/repair_e14/audit.py) |
| Check the original candidate pool | [Projection search](../studies/repair_e11b_eval/containment.py), [adjudication](../studies/repair_e13/adjudicate.py) |
| Compute results | [Outcomes, bound and gain/loss accounting](../studies/repair_e14/score.py), [paired comparisons](../studies/repair_e13/analyze.py), [database resampling](../studies/repair_e11b_eval/evaluate.py) |
| Check the comparison across reviewers | [Fixed histories](../studies/repair_e13/fixed_prefix.py), [scoring](../studies/repair_e13/fixed_analysis.py), [cross-model intervals](../studies/repair_e13/cross.py) |

## Policy analysis on the saved records

The [policy implementation](../theory/transfer.py) makes decisions on the
recorded histories. [Cost accounting](../summarize_policies.py) charges
only the action chosen for each request. The [quota checks](../verify_scan.py)
reconstruct the counts from the inputs, and the [table checks](../check_tables.py)
compare the reported values to the verified CSVs.

## Study order

1. [E12](../studies/repair_e12/PLAN.md) generated the Qwen histories,
   probes and decisions later used in E13 and E14. It also contains
   earlier 8B controls. The paper's model comparison uses the 32B runs.
   The [dependency list](../studies/repair_e12/dependencies.sha256)
   identifies the earlier code required for the frozen pipeline.
2. [E13](../studies/repair_e13/PLAN.md) generated the Gemma histories
   on the same requests. It added masked Qwen reviews and a
   [fixed-history comparison](../studies/repair_e13/FIXED_PREFIX.md).
3. [E14](../studies/repair_e14/PLAN.md) reused the attempts, executed
   the two probe plans and constructed B from C's actual sampled rows.
   [The execution step](../studies/repair_e14/complete.py) records
   previously unseen proposals. [Replay](../studies/repair_e14/replay.py)
   checks them again. [The seal](../studies/repair_e14/seal.py)
   fixes predictions before evaluation.
4. [E15](../studies/repair_e15/README.md) freezes the primary comparison
   on previously reserved databases. It adds field budgets, allocation
   comparisons, [single-batch risk](../theory/risk.py) and timing checks.
5. [E16](../studies/repair_e16/README.md) revisits those fixed records
   after seeing the replication results. It evaluates a strict target
   across field budgets, fits a masked-review scheduler and compares
   quota fractions on reserved BIRD.
6. [E17](../studies/repair_e17/README.md) scans a common set of integer
   targets on the four discovery batches, comparing gain guarantees over
   all schedules and absolute scores against always stopping. It reuses
   the existing records. The [renderer](budget_figures.py)
   checks Figures 1 and 3 against the regenerated results.

## Environment and archive boundary

The original discovery runs used Python 3.12, SQLite 3.46.1 and SQLGlot 30.41.0.
The [inference environment](../studies/repair_e11c/generation/environment.txt),
[Qwen weight checksums](../studies/repair_e13/qwen_weights.sha256),
[Gemma revision](../studies/repair_e13/model.json) and
[Gemma weight checksums](../studies/repair_e13/gemma_weights.sha256)
describe the original B200 setup. The workload consists of the filtered
BIRD training sample and Spider 1.0 public test split. Panel manifests list
the [BIRD](../studies/repair_e13/bird/manifest.json) and
[Spider](../studies/repair_e13/spider/manifest.json) snapshot identifiers.
Discovery excludes all 14 reserved BIRD databases. E15 uses them for
replication. Its [manifest](../studies/repair_e15/data/reserved_manifest.json)
records their snapshots and all 1,829 source indices.

The original study scripts for inference, archival checks and packaging
operate on a full run directory. The portable checkout omits the private
run tree, including SQL-bearing shards, raw prompts, original release
manifests for those shards, and machine-specific job launchers. It also
omits the databases and model weights. A fresh inference run can produce
different output even with identical decoding settings.

For maintainers with the original archive, copy the `paper` directory
beside its `studies` directory in an isolated copy. From that root, the
following commands check the full run and regenerate the portable inputs
in a new directory. These commands require those additional files.
The standard checkout can run the [paper analysis](README.md) directly.

```bash
export PYTHONHASHSEED=0
python3 -B studies/repair_e12/verify.py
python3 -B studies/repair_e13/verify_all.py
python3 -B studies/repair_e14/verify.py
python3 -B paper/export.py exported
```

Compare decompressed JSON Lines when compression libraries differ.
The portable release's [input checksums](inputs.sha256) cover the four
shipped files and the schema dimensions used for the capacity analysis.
