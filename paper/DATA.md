# Portable input format

The four files in [data](data) are gzip-compressed JSON Lines, one line
per request and model. The filename gives the workload and model. Read a
single file with Python's standard library.

```python
import gzip
import json

with gzip.open("paper/data/spider_32B.jsonl.gz", "rt") as source:
    r = next(row for row in map(json.loads, source) if row["id"] == 1436)
    print(r["pair"]["example"])
```

## What is recorded

| Key | Meaning |
| --- | --- |
| `id`, `source`, `db` | Zero-based study ID, original source index and database name. Use the workload and model as part of the key. |
| `pool` | The distinct draft SQL statements in first-occurrence order, each represented by `[bag_id, width, row_count]`. |
| `reference`, `reference_rows` | Reference bag ID and row count. A missing reference has a null ID. |
| `recoverable` | Whether at least one original draft can match the reference after an order-preserving projection of its output columns. |
| `verified_group`, `ordered_ref` | Group ID for equal reference SQL on one database snapshot, shared across models, and the original reference-order flag. |
| `replay_issue` | Previously observed execution or review discrepancy used for sensitivity checks. |
| `main` | Review after the fixed initial repair procedure. |
| `pair` | Review after two distinct queries execute and agree. Absent for ineligible requests. |

Bag IDs are positive integers assigned separately for each request. They
preserve equality of typed row multisets across drafts, deliveries and the
reference. Null means no successful result. A successful empty result has
an ID and zero rows. The screening test compares both bag IDs and widths.
The final scoring rule compares bag IDs and counts an unverifiable
reference as zero. Neither row order nor a change of width between two
empty bags affects the final score.

Each branch records the following fields.

| Key | Meaning |
| --- | --- |
| `answers` | Arm to `[delivered_bag_id, charged_SQL_statements, total_model_tokens]`, including the existing history and any fallback. |
| `kind` | `no_probe`, `same`, `order` or `set`, comparing the two sampling plans. |
| `prompts` | Local equality identifiers for the complete Q, B and C inputs. These IDs have scope within one branch. |
| `sizes` | Numbers of fields in Q and C, and the number common to both. |
| `early` | Shared early return in the guarded comparison. |
| `max_chars` | Longest example display in characters on the path. |
| `same_action` | Whether a repeated C call returned the same action and SQL. Null for requests without a repeat. |
| `fixed_qwen_hit` | Correctness of the Qwen reviewer on Gemma's fixed two-query history, when available. |
| `example` | Filter categories and row counts for the two worked examples in Table 8. |

The primary arms are defined in the [paper guide](README.md). `R` is the
repeat of C used only to assess stability. `joint` shows all checks.
`selective` follows the recorded display policy. A protected arm starting
with `safe_` applies the recorded early returns and fallback rules.

## What can be verified

[The evaluator](evidence.py) recomputes eligibility from the first two
distinct drafts, checks all drafts for shared errors, scores the returned
answers, and checks reuse and SQL budgets. [The analysis](tables.py)
reconstructs paired gains and losses, the bound, means, intervals and
sensitivity checks. The inputs retain observed costs, projection flags,
prompt equality, and the fixed-reviewer outcomes. Rechecking those facts
against actual cells or model outputs requires the full working archive.

[The export code](export.py) creates the records after execution and
adjudication. It uses a fixed list of fields and assigns small integer
IDs to result bags and prompts. It does not emit SQL text, returned
values, question text, credentials, or model reasoning. The example
filter names are presentation labels for two requests and never
participate in scoring.

## Field budgets and old schedules

The [replication files](../studies/repair_e15/README.md) extend the
four discovery inputs with reserved BIRD and narrower field plans.
The [new score file](../studies/repair_e16/data/masked.jsonl.gz) stores
only the panel, model, database, request ID and masked-review prediction.
The [analysis guide](../studies/repair_e16/README.md) explains the
training splits and the six output CSVs. The [fixed-target analysis](../studies/repair_e17/README.md)
uses the same histories and stores success percentages in both CSVs.
The earlier E16 risk fields report failure probabilities.
