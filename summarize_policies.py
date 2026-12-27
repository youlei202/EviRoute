"""Reproduce the two policy edits, their costs, and the introductory matrices.

Run at the root of the offline package. CSV rows go to stdout. Only the
chosen policy's logical calls are charged. No new SQL or model inference.
"""

import csv
import gzip
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()


def table(folder, name):
    with (ROOT / folder / (name + ".csv")).open() as f:
        return {(r["panel"], r["model"]): r for r in csv.DictReader(f)}


def summarize():
    facts = table("theory/results", "agreement")
    base = table("paper/results", "table3_agreement")
    for (panel, model), stats in facts.items():
        total = Counter()
        with gzip.open(ROOT / "paper/data" / f"{panel}_{model}.jsonl.gz", "rt") as src:
            for r in map(json.loads, src):
                p = r["pool"]
                if len(p) < 2 or p[0][0] is None or p[0][:2] != p[1][:2]:
                    assert "pair" not in r
                    continue
                total["n"] += 1
                pair = r["pair"]
                empty = p[0][2] == 0
                fields = pair["sizes"]
                equal = fields["c"] == fields["both"] == fields["q"]
                actions = {a: a for a in "IMQC"}
                actions["T(I)"] = "Q" if empty else "I"
                actions["F"] = "C" if equal else "Q"
                # Labels enter only after the schedules have committed.
                gold = r["reference"]
                hits = {}
                for schedule, a in actions.items():
                    answer, sql, tokens = pair["answers"][a]
                    hits[schedule] = int(gold is not None and answer == gold)
                    total[schedule, "hits"] += hits[schedule]
                    total[schedule, "reviews"] += a != "I"
                    total[schedule, "sql"] += sql
                    total[schedule, "tokens"] += tokens
                    assert sql <= 4
                old = max(hits["I"], hits["M"])
                if empty:
                    total["E", old, hits["Q"]] += 1
                else:
                    total["Q_extra"] += hits["Q"] - old
                if not equal:
                    total["D", hits["C"], hits["Q"]] += 1
        n = total["n"]
        assert n == int(stats["n"])
        assert total["T(I)", "reviews"] == int(stats["empty"])
        assert total["F", "hits"] == int(stats["F"])
        assert total["E", 0, 1] - total["E", 1, 0] == int(stats["L"])
        assert total["D", 1, 0] == int(stats["U"])
        for action in "IMQC":
            assert total[action, "hits"] == int(base[panel, model][action])
        summary = {
            "panel": panel,
            "model": model,
            "N": n,
            "nonempty_Q_minus_best_IM": total["Q_extra"],
        }
        summary.update(
            {f"{tag}_{i}{j}": total[tag, i, j] for tag in "ED" for i in range(2) for j in range(2)}
        )
        for schedule in ("I", "T(I)", "M", "Q", "F", "C"):
            out = {k: total[schedule, k] for k in ("hits", "reviews", "sql", "tokens")}
            out["mean_sql"] = f"{out['sql'] / n:.2f}"
            out["mean_tokens"] = f"{out['tokens'] / n:.0f}"
            yield dict(**summary, policy=schedule, **out)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use Python without -O.")
    rows = list(summarize())
    writer = csv.DictWriter(sys.stdout, fieldnames=list(rows[0]), lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
