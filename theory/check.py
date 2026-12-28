"""Independent finite checks of the policy bounds. Python 3.12, standard library."""

import argparse
import csv
import random
from fractions import Fraction
from itertools import combinations, product
from pathlib import Path

from figure import figures
from transfer import HERE, Budget, Trace, clip, outputs, override, save_outputs


def brute(e, s, differences, k):
    """Enumerate all I/M schedules, then average the randomized rewrite exactly."""
    n = len(differences)
    vals = []
    for m in range(k + 1):
        for selected in combinations(range(n), m):
            old = sum(differences[i] for i in selected)
            other = [i for i in selected if i >= e]
            if k < e:
                new = Fraction(k * s, e)
            else:
                size = min(k - e, len(other))
                retained = [sum(differences[i] for i in keep) for keep in combinations(other, size)]
                new = s + Fraction(sum(retained), len(retained))
            vals.append(new - old)
    return min(vals)


def check_budgets():
    rng = random.Random(79)
    count = 0
    for n in range(1, 6):
        for e in range(n + 1):
            flags = [True] * e + [False] * (n - e)
            for diffs in product((-1, 0, 1), repeat=n):
                # Feasible Q-I differences. A shift in s is additive for fixed k and e.
                s = sum((i % 2) - int(d < 0) for i, d in enumerate(diffs[:e]))
                budget = Budget(
                    n, e, s, diffs[:e].count(1), diffs[e:].count(1), diffs[e:].count(-1)
                )
                for k in range(n + 1):
                    assert budget.lower(k) == brute(e, s, diffs, k), (budget, diffs, k)
                    mask = set(rng.sample(range(n), rng.randrange(k + 1)))
                    base = ["M" if i in mask else "I" for i in range(n)]
                    plan = override(flags, base, k, rng)
                    assert plan.count("Q") == min(e, k)
                    assert all(
                        (a != "M" or (i in mask and i >= e)) and (a != "Q" or i < e)
                        for i, a in enumerate(plan)
                    )
                    assert plan.count("Q") + plan.count("M") <= k
                    assert override(flags, base) == ["Q"] * e + base[e:]
                    count += 1
    print(f"{count:,} exact quota checks passed (all ternary M-I vectors through n=5).")


def value(t, g):
    i, m, q, c, d = t.i, t.m, t.q, t.c, t.different
    gain = min(int(q == g) - int(a == g) for a in (i, m)) if i == 0 else 0
    harm = max(
        int(a == g) - int((q if clip(name, d) == "Q" else a) == g)
        for name, a in zip("IMQC", (i, m, q, c))
    )
    assert gain - harm == t.coefficient(g)
    return gain - harm


def check_support():
    # 0 denotes the empty bag, 1..3 nonempty bags. Label 4 matches no answer.
    # Enumerate arbitrary groups of two rows with the same unknown reference.
    patterns = set()
    for i, m, q, c, d in product(range(4), range(4), range(4), range(4), (0, 1)):
        t = Trace("db", 0, 0, i == 0, bool(d), i, m, q, c, q)

        scores = tuple(value(t, g) for g in range(5))
        assert t.range() == (min(scores), max(scores))
        patterns.add((t.active, scores))
    for (a, x), (b, y) in product(patterns, repeat=2):
        varying = len({v + w for v, w in zip(x, y)}) > 1
        assert varying == (a or b)
    print(f"Sharp rewrite bounds and {len(patterns) ** 2:,} paired support checks passed.")


def records(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def check_frozen(folder=None):
    report = outputs()
    for name, result in report.items():
        expected = records(HERE / "results" / (name + ".csv"))
        assert expected == [{k: str(v) for k, v in row.items()} for row in result], name
    assert figures() == (HERE.parent / "paper/figures/quota-points.tex").read_text()
    for row in records(HERE.parent / "paper/results/table3_agreement.csv"):
        key = (row["panel"], row["model"])
        item = next(o for o in report["agreement"] if (o["panel"], o["model"]) == key)
        assert tuple(item[k] for k in ("n", "C", "changed")) == tuple(
            int(row[k]) for k in ("n", "C", "changed")
        )
    for row in records(HERE.parent / "paper/results/table5_samplers.csv"):
        key = (row["panel"], row["model"])
        item = next(o for o in report["guarded"] if (o["panel"], o["model"]) == key)
        assert all(item[k] == int(row[k]) for k in ("n", "Q", "B", "C", "changed"))
    if folder is not None:
        save_outputs(report, folder)
    print("Verified six policy CSVs and the supplementary expectation curves against the recorded histories.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Use Python without -O.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="keep verified policy CSVs in a new directory")
    args = parser.parse_args()
    check_support()
    check_budgets()
    check_frozen(args.out)
