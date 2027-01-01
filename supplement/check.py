"""Independent, standard-library audit of the aggregate data in this supplement.

Run python3.12 -BS supplement/check.py. No code or data outside the supplement
are used. The input counts are additive by database. See README.md for scope.
"""

import csv
import random
import sqlite3
from collections import Counter, defaultdict
from fractions import Fraction
from functools import lru_cache
from math import comb
from pathlib import Path
from typing import NamedTuple

BASE = Path(__file__).resolve().parent


def read(name):
    with (BASE / "data" / (name + ".csv")).open(newline="") as stream:
        return list(csv.DictReader(stream))


def key(row):
    return row["panel"], row["model"], row["cap"]


class Counts(NamedTuple):
    N: int
    p: int
    z: int
    ell: int
    a: int
    b: int
    loss_other: int
    U: int
    stop_hits: int

    @property
    def e(self):
        return self.p + self.z + self.ell

    @property
    def s(self):
        return self.p - self.ell

    @property
    def L(self):
        return self.s - self.a


@lru_cache(maxsize=16384)
def distribution(p, z, ell, k):
    """Integer multiplicities for the signed sum of a uniform k-subset."""
    totals = Counter()
    for i in range(max(0, k - z - ell), min(k, p) + 1):
        for j in range(max(0, k - i - z), min(k - i, ell) + 1):
            totals[i - j] += comb(p, i) * comb(ell, j) * comb(z, k - i - j)
    n = comb(p + z + ell, k)
    assert totals.total() == n > 0
    below = 0
    for v in sorted(totals):
        below += totals[v]
        if 20 * below > n:
            return v, totals, n
    raise AssertionError("Missing quantile")


def laws(x, k, stop=False):
    """Each relevant schedule gives a constant plus the sum of retained gains."""
    assert 0 <= k <= x.N
    if k <= x.e:
        yield 0 if stop else -min(k, x.a + x.b), distribution(x.p, x.z, x.ell, k)
        return
    yield x.s if stop else x.L, distribution(0, 0, 0, 0)
    if stop:
        return
    t, h = k - x.e, min(k - x.a, x.N - x.e)
    r = x.N - x.e - x.loss_other
    # The longest prefix through r, then every longer prefix with a drop.
    for m in range(max(t + 1, min(r, h)), h + 1):
        p, ell = min(x.b, m), max(m - r, 0)
        yield x.L - p + ell, distribution(p, m - p - ell, ell, t)


def floor(x, k, stop=False):
    return min(base + quantile for base, (quantile, _, _) in laws(x, k, stop))


def success(x, k, c, stop=False):
    return min(
        Fraction(sum(n for v, n in freq.items() if base + v >= c), total)
        for base, (_, freq, total) in laws(x, k, stop)
    )


def threshold(values, c):
    last = max((i for i, v in enumerate(values, 1) if v < c), default=0)
    return last + 1 if last < len(values) else None


def check_target(x, row, floors):
    c = int(row["c"])
    expected = (x.N, x.e, x.L, x.L - x.b, x.s, x.U, x.stop_hits, x.stop_hits + c)
    names = ["N", "e", "L", "L_minus_b", "s", "U", "stop_hits", "absolute_target"]
    assert tuple(int(row[n]) for n in names) == expected
    phase = (
        "nonloss"
        if c == 0
        else "examples"
        if c <= x.L - x.b
        else "retention"
        if c <= x.L
        else "infeasible"
    )
    assert phase == row["phase"]
    for stop, field, prefix in [(False, "K95_all", "success"), (True, "K95_stop", "stop")]:
        k = threshold(floors[stop], c)
        assert str(k or "") == row[field]
        for offset, suffix in [(-1, "_before_pct"), (0, "_at_pct")]:
            value = row[prefix + suffix]
            if k is None:
                assert value == ""
            else:
                pct = round(float(100 * success(x, k + offset, c, stop)), 8)
                assert pct == float(value), (key(row), c, field, k, pct, value)


def check_omission(x, subset, row):
    small = Counts(*(a - b for a, b in zip(x, subset)))
    names = ["N", "e", "s", "negative", "a", "b", "loss_other", "L", "U", "G"]
    assert tuple(int(row[n]) for n in names) == (
        small.N,
        small.e,
        small.s,
        small.ell,
        small.a,
        small.b,
        small.loss_other,
        small.L,
        small.U,
        small.L - small.U,
    )
    # Check every early quota in the proposed suffix. For later quotas the
    # monotonicity in Theorem 3 makes the first pass and its predecessor enough.
    if small.L < 17:
        assert row["K95_c17"] == ""
        return
    k = int(row["K95_c17"])
    assert floor(small, k - 1) < 17
    assert all(floor(small, i) >= 17 for i in range(k, max(small.e, k) + 1))


def interval(group):
    rng = random.Random(20261227)
    dbs = [group[n] for n in sorted(group)]
    vals = []
    for _ in range(4000):
        sample = rng.choices(dbs, k=len(dbs))
        vals.append(100 * sum(x.L - x.U for x in sample) / sum(x.N for x in sample))
    vals.sort()
    result = []
    for level in (0.025, 0.975):
        y = level * (len(vals) - 1)
        i = int(y)
        value = vals[i] + (y - i) * (vals[i + 1] - vals[i])
        result.append(f"{round(value, 4):.2f}")
    return "$[" + ",".join(result) + "]$"


def check_queries():
    script = (BASE / "trace.sql").read_text()
    ddl, rest = script.split("-- Draft 1\n")
    first, rest = rest.split("-- Draft 2\n")
    second, repair = rest.split("-- The hand-written repair\n")
    db = sqlite3.connect(":memory:")
    db.executescript(ddl)
    for sql in (first, second):
        result = db.execute(sql)
        assert len(result.description) == 1 and not result.fetchall()
    assert db.execute(repair).fetchall() == [("Ada",), ("Cal",)]
    db.close()


def main():
    if not __debug__:
        raise SystemExit("Run without -O.")
    discovery = {}
    expected = {
        ("32B", "one"): (79, 74.3531, 92),
        ("Gemma31B", "one"): (58, 100, 163),
        ("32B", "zero"): (77, 69.6691, 90),
        ("32B", "field"): (82, 99.987, 107),
        ("Gemma31B", "zero"): (54, 100, 145),
        ("Gemma31B", "field"): (58, 100, 163),
    }
    expected_costs = {
        "Empty": [365, 3543, 10102, 3198349, 166850, 514.82],
        "All": [4721, 3564, 15391, 12706118, 2109140, 6712.53],
    }
    check_queries()
    # Section A.5 and the transient counterexample in Section B.
    toy = Counts(3, 1, 0, 0, 0, 1, 1, 0, 1)
    assert [success(toy, k, 1) for k in (2, 3)] == [Fraction(1, 2), 1]
    early = Counts(20, 19, 0, 1, 0, 0, 0, 0, 1)
    assert [1 - success(early, k, 1) for k in (1, 2, 3)] == [Fraction(1, 20), Fraction(1, 10), 0]

    groups = defaultdict(dict)
    for row in read("counts"):
        groups[key(row)][row["db"]] = Counts(*(int(row[n]) for n in Counts._fields))
    assert len(groups) == 18 and sum(map(len, groups.values())) == 784
    totals = {g: Counts(*map(sum, zip(*group.values()))) for g, group in groups.items()}
    targets, omitted = read("targets"), read("omissions")
    assert len({(*key(r), r["c"]) for r in targets}) == len(targets) == 912
    assert len({(*key(r), r["omit"]) for r in omitted}) == len(omitted) == 756
    table = (BASE / "data/omissions.tex").read_text().splitlines()
    assert len(table) == 16
    for i, (g, x) in enumerate(totals.items()):
        panel, model, cap = g
        full = [floor(x, k) for k in range(1, x.N + 1)]
        if panel == "reserved":
            n0 = totals["bird", model, cap].N
            for goal, c in [("zero", 0), ("one", 1), ("field", x.U + 1)]:
                old = discovery[model, goal]
                k = (old * x.N + n0 - 1) // n0
                new = threshold(full, c)
                fail = float(100 * (1 - success(x, k, c)))
                print(g, "target", c, "transfer", k, f"failure {fail:.8f}%", "recomputed", new)
                assert (k, round(fail, 4), new) == expected[model, goal]
            continue
        if panel == "bird" and cap == "6x24":
            for goal, c in [("zero", 0), ("one", 1), ("field", x.U + 1)]:
                discovery[model, goal] = threshold(full, c)
        stop = [floor(x, k, True) for k in range(1, x.N + 1)]
        rows = [r for r in targets if key(r) == g]
        assert {int(r["c"]) for r in rows} == set(range(57))
        for row in rows:
            check_target(x, row, (full, stop))
        deletions = [r for r in omitted if key(r) == g]
        assert {r["omit"] for r in deletions} == groups[g].keys()
        for row in deletions:
            check_omission(x, groups[g][row["omit"]], row)
        ci = interval(groups[g])
        finite = [int(r["K95_c17"]) for r in deletions if r["K95_c17"]]

        def span(values):
            seq = list(values)
            return f"$[{min(seq)},{max(seq)}]$" if seq else r"$\varnothing$"

        quota = str(threshold(full, 17) or r"$\varnothing$")
        expected_row = [
            str(x.L),
            span(int(d["L"]) for d in deletions),
            quota,
            f"{len(finite)}/{len(deletions)}",
            span(finite),
            "$" + str(x.L - x.U) + "$",
            span(int(d["G"]) for d in deletions),
            ci + r"\\",
        ]
        assert table[i].split(" & ")[2:] == expected_row
        print(g, "quota", quota, "feasible deletions", len(finite), "interval", ci)
        if g == ("spider", "32B", "2x8"):
            for k in (281, 282, 559, 560):
                s = success(x, k, 17)
                assert s == Fraction(
                    sum(comb(15, j) * comb(k - 36, 104 - j) for j in range(6)), comb(k - 21, 104)
                )
                print(f"  K={k}: {float(100 * s):.8f}%")
    costs = read("costs")
    for rule in ("Empty", "All"):
        rows = [r for r in costs if r["scope"] == rule]
        assert len(rows) == 4
        for row in rows:
            x = totals[row["panel"], row["model"], "6x24"]
            assert int(row["reviews"]) == (x.e if rule == "Empty" else x.N)
            if rule == "Empty":
                assert int(row["hits"]) == x.stop_hits + x.s
        pooled = [
            sum(int(r[n]) for r in rows) for n in ("reviews", "hits", "sql", "tokens", "rows")
        ]
        pooled.append(round(sum(float(r["probe_ms"]) for r in rows), 2))
        assert pooled == expected_costs[rule]
    print(
        "OK: 912 targets x 2 comparators, 756 deletions, 16 intervals, 6 transfers, costs, SQLite."
    )


if __name__ == "__main__":
    main()
