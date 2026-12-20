"""Cross-check the separate report against the project's unmodified merger in a scratch folder."""

import csv
import sys
import tempfile
from collections import Counter
from pathlib import Path

sys.dont_write_bytecode = True
import compare
from integrity import build
from phase5_review import SOURCE, merge, read, require
from phase5_review_pairs import analyze, summarize

D = compare.D


def rows(p):
    with p.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def check():
    out = D / "comparison"
    paths = {i: D / "reviewers" / i / "votes.csv" for i in "12"}
    with tempfile.TemporaryDirectory(dir=D) as t:
        scratch = Path(t) / "out"
        merge(paths, scratch)
        scores = read(scratch / "scores.json")
        pending = rows(out / "pending.csv")
        require(
            {r["slot"] for r in pending}
            == {s for s, r in scores.items() if r["pending"]},
            "unresolved",
        )
        require(
            len(rows(out / "all_votes.csv")) == len(rows(scratch / "audit.csv")) == 705,
            "fields",
        )
        require(
            len(rows(out / "exceptions.csv")) == len(rows(scratch / "exceptions.csv")),
            "exceptions",
        )
        all_scores = rows(scratch / "deliveries.csv")
        require(len(all_scores) == 552, "deliveries")
        for group in rows(out / "groups.csv"):
            selected = [
                r
                for r in all_scores
                if all(r[k] == group[k] for k in ("arm", "panel", "model"))
            ]
            require(len(selected) == int(group["n"]), "subgroup")
            for k in (*compare.FIELDS.values(), "Y"):
                totals = tuple(
                    sum(int(r[side + "_" + k]) for r in selected)
                    for side in ("lower", "upper")
                )
                require(compare.show(totals) == group["reviewed_" + k], k)
        for s, detail in zip(
            summarize(analyze(scores)), rows(out / "pair_counts.csv"), strict=True
        ):
            require(all(str(v) == detail[k] for k, v in s.items()), "pair summary")
        for r in rows(out / "deltas.csv"):
            for name, folder in [("original", SOURCE), ("reviewed", scratch)]:
                data = rows(folder / "paired_summary.csv")
                (match,) = [
                    item
                    for item in data
                    if item["style"] == "equivalent"
                    and item["pipeline"] == item["seed"] == "all"
                    and all(item[k] == r[k] for k in ("panel", "model", "metric"))
                ]
                for weight in ("request", "state"):
                    for side, abbrev in [("low", "lo"), ("high", "hi")]:
                        require(
                            f"{100 * float(match[weight + '_delta_' + side]):.2f}"
                            == r[name + "_" + weight + "_" + abbrev + "_pp"],
                            "paired difference",
                        )
        counts = Counter(r["status"] for r in rows(out / "all_votes.csv"))
        require(counts["fixed"] + counts["check_fixed"] == 101, "originally fixed")
        require(
            counts["agree"] + counts["uncertain"] + counts["disagree"] == 604,
            "originally pending",
        )
    require(
        build() == (D / "checks" / "original.sha256").read_text(),
        "original files changed",
    )
    print(
        "PASS: independent import of both CSVs via the original merge routine, 552 investigations, 705 decisions, 16 groups, 138 pairs, both weightings and all original hashes."
    )


if __name__ == "__main__":
    check()
