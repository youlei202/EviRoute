"""Replay the partial-cap scenarios with exact integer counts. Python 3.10+."""

import csv
import itertools
from collections import Counter, defaultdict
from fractions import Fraction
from functools import lru_cache
from math import comb
from pathlib import Path

from frontier import frontier, interpolate, query

ROOT = Path(__file__).resolve().parent
SHARES = (0, 25, 50, 75, 100)


def read(name):
    with (ROOT / "data" / (name + ".csv")).open(newline="") as stream:
        return list(csv.DictReader(stream))


def key(row):
    return row["panel"], row["model"], row["cap"]


@lru_cache(120000)
def C(n, k):
    return comb(n, k) if 0 <= k <= n else 0


@lru_cache(30000)
def quantile(wins, ties, losses, draw):
    """Lower 95% floor. Assign special positions, rather than drawing from a large urn."""
    m = wins + ties + losses
    assert 0 <= draw <= m
    masses = Counter()
    for j in range(max(0, losses - (m - draw)), min(losses, draw) + 1):
        ways = C(draw, j) * C(m - draw, losses - j)
        for i in range(max(0, wins - (m - draw - losses + j)), min(wins, draw - j) + 1):
            masses[i - j] += ways * C(draw - j, i) * C(m - draw - losses + j, wins - i)
    total = C(m, losses) * C(m - losses, wins)
    assert total == masses.total()
    n = 0
    for v in sorted(masses):
        n += masses[v]
        if 20 * n > total:
            return v
    raise AssertionError


def run(x, c, base):
    N, p, z, loss, a, b, w = (
        x[t] for t in ("N", "p", "z", "ell", "a", "b", "loss_other")
    )
    e, s = p + z + loss, p - loss
    r = N - e - w
    assert 0 < c and a + b <= min(e, base)
    if c > s - a:
        return "infeasible", None, None, None, 0
    if c <= s - a - b:
        # All observed starting caps already admit every beneficial review.
        # With positive c, earlier k <= a+b cannot pass in any of these scenarios.
        D = 1 + max(
            [k for k in range(1, e + 1) if quantile(p, z, loss, k) < c + a + b] + [0]
        )
        assert D <= e
        return "coverage", [D] * len(SHARES), [D] * len(SHARES), None, 1
    # In the retention regime, for every tested cap, F(B) = tau(B).
    tau = [e] * (a + 1)
    t = 0
    for m in range(1, N - e + 1):
        h = max(0, m - r)
        u = min(m, b)
        # Gain = s-a - (u-h) + retained signed sum.
        if s - a - u + h + quantile(u, m - u - h, h, t) < c:
            t += 1
        tau.append(e + t)
    tau.extend([tau[-1]] * (N + 1 - len(tau)))
    assert len(tau) == N + 1

    def direct_pass(B, k):
        # Check all potentially binding prefix lengths directly by counting dropped values.
        # Among nonnegative prefixes the longest dominates.
        if k <= e:
            return quantile(p, z, loss, k) - min(B, a + b) >= c
        H = min(B - a, N - e)
        for m in range(max(k - e + 1, min(r, H)), H + 1):
            u, h, d = min(m, b), max(0, m - r), m - k + e
            if s - a + quantile(h, m - u - h, u, d) < c:
                return False
        return True

    def path(B0, share):
        def B(k):
            return ((100 - share) * B0 + share * k) // 100

        K = next(k for k in range(e + 1, N + 1) if tau[B(k)] <= k)
        assert tau[B(K)] == K
        assert direct_pass(B(K), K) and not direct_pass(B(K - 1), K - 1)
        if share < 100:
            assert (100 - share) * K <= 100 * tau[B0]
        if tau[B0] <= B0:
            assert K <= tau[B0]
        return K

    A = [path(e, v) for v in SHARES]
    P = [path(base, v) for v in SHARES]
    assert A == sorted(A) and A[-1] == P[-1]
    assert P == sorted(P, reverse=P[0] > P[-1])
    roots = [k for k in range(e + 1, N + 1) if tau[k] == k]
    assert roots == list(range(A[-1], A[-1] + len(roots)))
    return "retention", A, P, tau, len(roots)


def main():
    grouped = defaultdict(Counter)
    for row in read("counts"):
        grouped[key(row)].update(
            {t: int(row[t]) for t in ("N", "p", "z", "ell", "a", "b", "loss_other")}
        )
    rows = read("targets")
    anchors = {
        key(v)[:2]: int(v["K95_all"])
        for v in rows
        if v["cap"] == "6x24" and int(v["c"]) == 17
    }
    result = []
    cells = 0
    for v in rows:
        c = int(v["c"])
        batch = key(v)
        x = grouped[batch]
        F = frontier(**x, c=c)
        cells += len(F)
        assert all(j <= h for j, h in itertools.pairwise(F))
        diag = query(F, lambda k: k)
        assert diag == int(v["K95_all"] or len(F))
        if c == 0:
            continue
        e = x["p"] + x["z"] + x["ell"]
        B0 = anchors[batch[:2]]
        regime, A, P, tau, roots = run(x, c, B0)
        for start, direct in ((e, A), (B0, P)):
            assert [interpolate(F, start, q) for q in SHARES] == (
                direct or [len(F)] * len(SHARES)
            )
        if tau:
            assert F[e:] == tau[e:]
        assert sum(val == idx for idx, val in enumerate(F)) == roots
        assert ("examples" if regime == "coverage" else regime) == v["phase"]
        assert ("" if P is None else str(P[-1])) == v["K95_all"]
        result.append(
            [*batch, c, e, B0, regime, roots, *(A or [""] * 5), *(P or [""] * 5)]
        )
        if c == 17:
            print(
                batch,
                "e",
                e,
                "B0",
                B0,
                "K from e",
                A,
                "K from B0",
                P,
                "fixed points",
                roots,
            )
        if batch == ("spider", "32B", "2x8") and c == 17:
            with (ROOT / "data" / "spider-frontier.csv").open("w", newline="") as out:
                wr = csv.writer(out, lineterminator="\n")
                wr.writerow(["B", "F", "F_minus_B"])
                for B in range(B0, x["N"] + 1):
                    wr.writerow([B, tau[B], tau[B] - B])
            assert P == [205, 226, 262, 334, 560] and roots == 5
            assert F[238:240] == [300, 301] and F[205] == 273
            print(
                "Observed steps", Counter(tau[k + 1] - tau[k] for k in range(B0, P[-1]))
            )
            for B, k in ((121, 205), (205, 205), (559, 559), (560, 560)):
                m = B - x["a"]
                loss = m - (k - e)
                success = sum(C(x["b"], i) * C(m - x["b"], loss - i) for i in range(6))
                print(
                    "B, K, success (%)",
                    B,
                    k,
                    float(Fraction(100 * success, C(m, loss))),
                )
    with (ROOT / "data" / "scenarios.csv").open("w", newline="") as out:
        wr = csv.writer(out, lineterminator="\n")
        wr.writerow(
            ["panel", "model", "width", "c", "e", "B0", "regime", "fixed_points"]
            + [s + str(v) for s in ("e_share_", "B0_share_") for v in SHARES]
        )
        wr.writerows(result)
    print(cells, "frontier entries computed across 912 targets and configurations")
    assert cells == 1077300
    assert len(result) == 16 * 56


if __name__ == "__main__":
    main()
