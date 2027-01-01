"""Produce the complete width and share table from the supplied aggregate data."""

import random
from collections import defaultdict
from pathlib import Path

from check import Counts, key, read
from frontier import interpolate
from replay_budgets import BATCHES, WIDTHS, diagonal, front, sum_counts

BASE = Path(__file__).resolve().parent
SHARES = (0, 25, 50, 75, 100)
LABELS = ["BIRD, Qwen", "BIRD, Gemma", "Spider, Qwen", "Spider, Gemma"]


def tex(k, N):
    return str(k) if k <= N else r"$\infty$"


def main():
    grouped = defaultdict(dict)
    for r in read("counts"):
        grouped[key(r)][r["db"]] = Counts(*(int(r[t]) for t in Counts._fields))
    lines = []
    for label, batch in zip(LABELS, BATCHES):
        ids = sorted(grouped[batch + (WIDTHS[0],)])
        rng = random.Random(20261229)
        draws = [rng.choices(ids, k=len(ids)) for _ in range(1000)]
        B = diagonal(front(sum_counts(grouped[batch + (WIDTHS[0],)].values())))
        if lines:
            lines.append(r"\midrule")
        for col, width in enumerate(WIDTHS):
            dat = grouped[batch + (width,)]
            assert sorted(dat) == ids
            x = sum_counts(dat.values())
            F = front(x)
            thresholds = [tex(interpolate(F, B, q), x.N) for q in SHARES]
            # At terminal K=N, all three rules include all a inside wins.
            # Resampling uses each represented database as a single unit.
            margins = {db: entry.L for db, entry in dat.items()}
            inside = {db: entry.a for db, entry in dat.items()}
            assert all(sum(inside[name] for name in draw) <= B for draw in draws)
            count = sum(sum(margins[name] for name in draw) < 17 for draw in draws)
            if batch == ("spider", "32B") and width == "2x8":
                assert count == 301
            w = "$" + width.replace("x", r"{\times}") + "$"
            fields = [
                label if col == 0 else "",
                w,
                str(x.e),
                str(B),
                tex(F[x.e], x.N),
                *thresholds,
                str(count),
            ]
            lines.append(" & ".join(fields) + r"\\")
    (BASE / "data" / "shares.tex").write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
