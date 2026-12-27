"""Emit TikZ coordinates, one vertex per quota up to 20% of each cohort."""

import csv
from itertools import groupby
from pathlib import Path

HERE = Path(__file__).resolve().parent


def read(name):
    with (HERE / "results" / (name + ".csv")).open() as f:
        return list(csv.DictReader(f))


def figures():
    def key(r):
        return r["panel"], r["model"]

    by = {key(r): r for r in read("quotas")}
    lines = ["% From theory/figure.py, exact L_K and U_K for every integer K up to N/5."]
    for k, entries in groupby(read("curve"), key):
        data = list(entries)
        n, threshold = (int(by[k][j]) for j in ("n", "threshold"))
        assert len(data) == n + 1
        panel = k[0] + ("Q" if k[1] == "32B" else "G")
        label = "Qwen" if k[1] == "32B" else "Gemma"
        name = "BIRD" if k[0] == "bird" else "Spider"
        lines.append(
            rf"\newcommand{{\{panel}}}{{\budgetplot{{{name}, {label}}}"
            rf"{{{100 * threshold / n:.5f}}}{{{threshold}}}{{"
        )
        for index, row in enumerate(data):
            if index * 5 > n:
                break
            assert index == int(row["K"])
            lower = int(row["L_numerator"]) / int(row["L_denominator"])
            y = 100 * (lower - int(row["U"])) / n
            assert -2.6 < y < 2.6
            lines.append(f"({100 * index / n:.5f},{y:.5f})")
        lines.append("}}")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    print(figures(), end="")
