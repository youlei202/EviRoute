"""Cross-check Theorem 3 and Corollary 1 by direct combinatorial counting."""

import argparse
from collections import Counter
import csv
from functools import lru_cache
from fractions import Fraction
import hashlib
from math import comb
from pathlib import Path
import tempfile

from targets import HERE, MAX_TARGET, batches, build, prior


@lru_cache(maxsize=40000)
def histogram(plus, zero, minus, draw):
    """Counts for the signed sum, including ties and losses."""
    counts = Counter()
    for i in range(max(0, draw - zero - minus), min(plus, draw) + 1):
        for j in range(max(0, draw - zero - i), min(minus, draw - i) + 1):
            counts[i - j] += comb(plus, i) * comb(minus, j) * comb(zero, draw - i - j)
    total = comb(plus + zero + minus, draw)
    assert total == counts.total() > 0
    return counts, total


def quantile(plus, zero, minus, draw):
    """Largest integer whose lower tail is at most 5%, by direct subset counts."""
    counts, total = histogram(plus, zero, minus, draw)
    below = 0
    for gain in sorted(counts):
        below += counts[gain]
        if 20 * below > total:
            return gain
    raise AssertionError("no quantile")


def direct_floors(x, effects):
    """Scan all quotas using the distribution of retained calls, independently of Risk."""
    a, b = x.g_empty, x.g_other
    r = x.n - x.e - x.loss_other
    for k in range(1, x.n + 1):
        if k <= x.e:
            stop = quantile(*effects, k)
            yield stop - min(k, a + b), stop
            continue
        t = k - x.e
        full = x.s - a
        lowest = full
        # Theorem 3 restricts m to [0,h]. One prefix suffices up to r.
        h = min(k - a, x.n - x.e)
        for m in range(max(t + 1, min(h, r)), h + 1):
            wins = min(m, b)
            losses = max(0, m - r)
            ties = m - wins - losses
            kept = quantile(wins, ties, losses, t)
            lowest = min(lowest, full - (wins - losses) + kept)
        yield lowest, x.s


def check_curves(rows, x, effects):
    """Check all plotted and archived probabilities by counting retained subsets."""

    def chance(values, draw, needed):
        counts, den = histogram(*values, draw)
        return Fraction(sum(v for s, v in counts.items() if s >= needed), den)

    assert len(rows) == x.n + 1
    a, b = x.g_empty, x.g_other
    r = x.n - x.e - x.loss_other
    for k, row in enumerate(rows):
        c = row["c"]
        assert k == row["K"] and c == 17
        assert (row["visible"], row["retention_capacity"]) == (min(k, x.e), max(0, k - x.e))
        if k <= x.e:
            stop = chance(effects, k, c)
            worst = chance(effects, k, c + min(k, a + b))
        else:
            stop = Fraction(int(x.s >= c))
            full = x.s - a
            worst = Fraction(int(full >= c))
            t, h = k - x.e, min(k - a, x.n - x.e)
            for m in range(max(t + 1, min(h, r)), h + 1):
                pos, neg = min(b, m), max(0, m - r)
                need = c - full + pos - neg
                worst = min(worst, chance((pos, m - pos - neg, neg), t, need))
        assert prior.pct(stop) == row["stop_success_pct"]
        assert prior.pct(worst) == row["all_success_pct"]


def check(tables):
    with (prior.HERE / "results/caps.csv").open() as f:
        baseline = {(r["panel"], r["model"], r["cap"]): r for r in csv.DictReader(f)}
    index = {(r["panel"], r["model"], r["cap"], r["c"]): r for r in tables["targets"]}
    assert len(index) == len(tables["targets"]) == 16 * (MAX_TARGET + 1)
    quotas = 0
    for key, x, effects, u, initial in batches():
        base = baseline[key]
        if key[:2] == ("spider", "32B"):
            check_curves([r for r in tables["curves"] if r["cap"] == key[2]], x, effects)
        assert int(base["U"]) == u and int(base["L"]) == x.s - x.g_empty
        assert int(base["K95"]) == index[*key, 0]["K95_all"]
        assert base["strict_over_U_95"] == str(index[*key, u + 1]["K95_all"] or "")
        floors = list(direct_floors(x, effects))
        quotas += len(floors)
        assert len(floors) == x.n and floors[-1] == (x.s - x.g_empty, x.s)
        for c in range(MAX_TARGET + 1):
            row = index[*key, c]
            assert row["absolute_target"] == initial + c
            for col, field in enumerate(("K95_all", "K95_stop")):
                last = max((k for k, q in enumerate(floors, 1) if q[col] < c), default=0)
                k = None if last == x.n else last + 1
                assert row[field] == k, (key, c, field, row[field], k)
                if col == 0 and c > 0:
                    phase = "infeasible" if k is None else "examples" if k <= x.e else "retention"
                    assert phase == row["phase"]
                    if phase == "examples":
                        assert k == index[*key, c + x.g_empty + x.g_other]["K95_stop"]
                if k is not None and k > 1:
                    before, after = (
                        ("success_before_pct", "success_at_pct"),
                        ("stop_before_pct", "stop_at_pct"),
                    )[col]
                    assert row[before] <= 95 <= row[after]
            if c > x.s - x.g_empty:
                assert row["K95_all"] is None
            if c > x.s:
                assert row["K95_stop"] is None
    assert {
        phase: sum(r["phase"] == phase and r["c"] == 17 for r in tables["targets"])
        for phase in ("examples", "retention", "infeasible")
    } == {"examples": 5, "retention": 6, "infeasible": 5}
    assert quotas == 4 * 4721
    print(f"Verified {len(index)} common targets for two comparators and {quotas} positive quotas.")


def main():
    if not __debug__:
        raise SystemExit("Run without -O.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="copy the verified CSVs to a new directory")
    args = parser.parse_args()
    for manifest in (
        HERE / "release.sha256",
        prior.HERE / "release.sha256",
        prior.ev.HERE / "release.sha256",
    ):
        for line in manifest.read_text().splitlines():
            sha, path = line.split("  ")
            with (HERE.parents[1] / path).open("rb") as fp:
                assert hashlib.file_digest(fp, "sha256").hexdigest() == sha, path
    tables = build()
    check(tables)
    with tempfile.TemporaryDirectory() as work:
        prior.save(tables, Path(work))
        for name in tables:
            src = Path(work) / (name + ".csv")
            assert src.read_bytes() == (HERE / "results" / src.name).read_bytes(), name
        if args.output:
            args.output.mkdir(parents=True, exist_ok=False)
            prior.save(tables, args.output)


if __name__ == "__main__":
    main()
