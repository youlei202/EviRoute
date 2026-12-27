"""Verify the quota scan and the persistence of a strict crossing.

Run python3 -B verify_scan.py [archive_root] with Python 3.12. The default
root is the working directory. It must contain theory/ and paper/data/.
The script reads local records and writes the check totals to stdout.
"""

import argparse
import csv
import gzip
import json
from fractions import Fraction
from pathlib import Path

from theory.transfer import Budget


def enumerate_outside_counts(n, e, g, b, losses):
    """Directly maximize over the number of old nonempty reviews at s=0."""
    outside = [1] * b + [0] * (n - e - b - losses) + [-1] * losses
    prefix = [0]
    for delta in outside:
        prefix.append(prefix[-1] + delta)
    values = []
    for k in range(n + 1):
        if k < e:
            values.append(-min(k, g + b))
            continue
        # At k=e the two formulas must agree. Include it in this branch.
        t = k - e
        worst = max(
            min(g, k - m) + Fraction(max(0, m - t) * prefix[m], m or 1)
            for m in range(min(n - e, k) + 1)
        )
        values.append(-worst)
    return values


def check_small(n, e, g, b, losses):
    base = enumerate_outside_counts(n, e, g, b, losses)
    original = Budget(n, e, 0, g, b, losses)
    assert base == [original.lower(k) for k in range(n + 1)]
    assert all(x <= y for x, y in zip(base[e:], base[e + 1 :]))
    curves = crossings = 0
    # Each of the g positive M-I terms forces I=0. The other e-g slots
    # can each have I=1. Hence the full feasible range is g-e through e.
    for s in range(g - e, e + 1):
        # The old schedule's contribution is independent of s.
        direct = [x + (Fraction(k * s, e) if k < e else s) for k, x in enumerate(base)]
        assert direct == [v for _, v, _ in Budget(n, e, s, g, b, losses).scan(0)]
        curves += 1
        for u in range(n + 1):
            above = [v > min(k, u) for k, v in enumerate(direct)]
            assert above == sorted(above), (n, e, s, g, b, losses, u)
            crossings += 1
    return curves, crossings


def exhaustive():
    tables = curves = crossings = 0
    for n in range(1, 13):
        for e in range(n + 1):
            for g in range(e + 1):
                for b in range(n - e + 1):
                    for losses in range(n - e - b + 1):
                        c, k = check_small(n, e, g, b, losses)
                        tables += 1
                        curves += c
                        crossings += k
    assert (tables, curves, crossings) == (6187, 43315, 492387)
    print(
        f"n=1..12   {tables:,} count tables, {curves:,} curves, "
        f"{crossings:,} curve and U combinations passed"
    )


def read_counts(path):
    """Reconstruct scores directly from the portable execution records."""
    n = e = s = g = b = losses = u = 0
    nonempty_im = nonempty_extended = 0
    with gzip.open(path, "rt", encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            pool = row["pool"]
            eligible = len(pool) >= 2 and pool[0][0] is not None and pool[0][:2] == pool[1][:2]
            assert eligible == ("pair" in row)
            if not eligible:
                continue
            n += 1
            gold = row["reference"]
            branch = row["pair"]
            i, m, q, c = (int(gold is not None and branch["answers"][a][0] == gold) for a in "IMQC")
            if pool[0][2] == 0:
                e += 1
                s += q - i
                g += m > i
            else:
                b += m > i
                losses += m < i
                nonempty_im += q - max(i, m)
                nonempty_extended += q - max(i, m, int(row["recoverable"]))
            sizes = branch["sizes"]
            different = bool(sizes) and not sizes["q"] == sizes["c"] == sizes["both"]
            assert different == (branch["kind"] == "set")
            u += different and c > q
    return (n, e, s, g, b, losses, u), (nonempty_im, nonempty_extended)


def verify_records(root):
    expected = {}
    with (root / "theory/results/curve.csv").open(newline="", encoding="utf-8") as file:
        for row in csv.DictReader(file):
            key = row["panel"], row["model"]
            lower = Fraction(int(row["L_numerator"]), int(row["L_denominator"]))
            expected.setdefault(key, []).append((int(row["K"]), lower, int(row["U"])))
    assert len(expected) == 4
    total = 0
    for (panel, model), saved in sorted(expected.items()):
        counts, controls = read_counts(root / "paper/data" / f"{panel}_{model}.jsonl.gz")
        n, e, s, g, b, losses, u = counts
        batch = Budget(n, e, s, g, b, losses)
        actual = list(batch.scan(u))
        assert all(lo == batch.lower(k) and hi == min(k, u) for k, lo, hi in actual)
        assert len(actual) == n + 1 and actual == saved, (panel, model)
        assert actual[-1] == (n, s - g, u)
        first = next(k for k, lower, upper in actual if lower > upper)
        assert all(lower > upper for k, lower, upper in actual if k >= first)
        total += len(actual)
        print(
            f"{panel:6} {model:8}   {len(actual):,} quotas passed, K*={first}, "
            f"nonempty Q minus best I/M={controls[0]}, "
            f"minus expanded oracle={controls[1]}"
        )
    assert total == 4725
    print(f"All {total:,} recorded quotas match the exact scan.")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive_root", type=Path, nargs="?", default=Path.cwd())
    root = parser.parse_args().archive_root.resolve()
    exhaustive()
    verify_records(root)
