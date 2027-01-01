"""Exhaustive small-population verification independent of the prefix reduction."""

from collections import Counter
from fractions import Fraction
from functools import lru_cache
from itertools import combinations, combinations_with_replacement, product
from math import ceil, log1p, sqrt

from frontier import frontier, query

DELTAS = (Fraction(0), Fraction(1, 20), Fraction(1, 4), Fraction(1, 2), Fraction(9, 10))
PAIRS = sorted({(q - i, m - i) for q, i, m in product((0, 1), repeat=3)})


@lru_cache(None)
def floors(effects, draw):
    weights = Counter(map(sum, combinations(effects, draw)))
    total = weights.total()
    n = 0
    values = []
    for value, mass in sorted(weights.items()):
        n += mass
        while len(values) < len(DELTAS):
            delta = DELTAS[len(values)]
            if n * delta.denominator <= total * delta.numerator:
                break
            values.append(value)
    assert len(values) == len(DELTAS)
    return values


def exhaustive(batch, outside, limit=None):
    q = tuple(pair[0] for pair in batch)
    mask = tuple(pair[1] for pair in batch)
    e = len(q)
    N = e + len(outside)
    tables = [[[2 * N + 1] * N for _ in range(N + 1)] for _ in DELTAS]
    for cap in range(N + 1):
        for plan in combinations(range(N), cap):
            pool = tuple(outside[j - e] for j in plan if j >= e)
            if limit is not None and len(pool) > limit:
                continue
            inside = sum(mask[j] for j in plan if j < e)
            for k in range(1, N + 1):
                if k <= e:
                    f = floors(q, k)
                    base = -inside - sum(pool)
                else:
                    f = floors(pool, min(k - e, len(pool)))
                    base = sum(q) - inside - sum(pool)
                for table, floor in zip(tables, f):
                    table[cap][k - 1] = min(table[cap][k - 1], base + floor)
        if cap:
            for table in tables:
                table[cap] = list(map(min, table[cap], table[cap - 1]))
    return tables


def quota(scores, c):
    return 1 + max((k for k, v in enumerate(scores, 1) if v < c), default=0)


def test(max_n):
    stats = Counter()
    for N in range(1, max_n + 1):
        keys = range(1, N + 1)
        rules = [
            tuple(f(k) for k in keys)
            for f in (
                lambda k: k,
                lambda k: k // 2,
                lambda k, N=N: min(N, k + 1),
                lambda k: max(k - 2, 0),
                lambda k, N=N: N if k > N // 2 else 1,
            )
        ]
        for e in range(N + 1):
            for batch in combinations_with_replacement(PAIRS, e):
                s = sum(pair[0] for pair in batch)
                a = sum(pair[1] == 1 for pair in batch)
                for outside in combinations_with_replacement((-1, 0, 1), N - e):
                    stats["effect multisets"] += 1
                    b = outside.count(1)
                    unrestricted = exhaustive(batch, outside)
                    for limit in range(len(outside) + 1):
                        constrained = exhaustive(batch, outside, limit)
                        for direct, all_caps in zip(constrained, unrestricted):
                            for cap in range(N + 1):
                                assert direct[cap] == all_caps[min(cap, a + limit)]
                                stats["bounded floor checks"] += N
                    for delta, T in zip(DELTAS, unrestricted):
                        diag = [T[k][k - 1] for k in keys]
                        for c in range(N + 1):
                            F = [quota(row, c) for row in T]
                            counts = Counter(q for q, _ in batch)
                            exact = frontier(
                                N,
                                counts[1],
                                counts[0],
                                counts[-1],
                                a,
                                b,
                                outside.count(-1),
                                c,
                                delta,
                            )
                            assert F == exact, (batch, outside, c, delta, F, exact)
                            stats["frontier entries"] += N + 1
                            eq = quota(diag, c)
                            if c:
                                assert all((F[k] <= k) == (eq <= k) for k in keys)
                                assert (
                                    min((k for k in keys if F[k] == k), default=N + 1)
                                    == eq
                                )
                                stats["positive target problems"] += 1
                            for beta in rules:
                                actual = quota([T[B][k] for k, B in enumerate(beta)], c)
                                predicted = 1 + max(
                                    (j for j, B in enumerate(beta, 1) if F[B] > j),
                                    default=0,
                                )
                                assert (
                                    actual
                                    == predicted
                                    == query(exact, lambda j, beta=beta: beta[j - 1])
                                )
                                if actual <= N:
                                    assert F[beta[actual - 1]] == actual
                                stats["nondecreasing rule checks"] += 1
                            if not (delta and 0 <= c <= s - a):
                                continue
                            gamma = -log1p(-float(delta))
                            for B0 in range(a + b, N + 1):
                                D = F[B0]
                                for share in range(5):
                                    rule = [
                                        ((4 - share) * B0 + share * k) // 4
                                        for k in keys
                                    ]
                                    K = quota([T[B][k] for k, B in enumerate(rule)], c)
                                    assert min(D, eq) <= K <= max(D, eq)
                                    assert K * (4 - share) <= 4 * D
                                    assert K / D <= 1 + 1 / (
                                        (4 - share) / 4 + 2 * sqrt(gamma / N)
                                    )
                                    if not c:
                                        stats["zero-target share checks"] += 1
                                    if K > D:
                                        assert D > max(e, B0)
                                        z = s - c
                                        assert a <= z < min(e, a + b)
                                        target = int(c == 0)
                                        # Keep masked effects and replace the visible
                                        # effects by z+target wins and ties.
                                        twin = frontier(
                                            N,
                                            z + target,
                                            e - z - target,
                                            0,
                                            a,
                                            b,
                                            outside.count(-1),
                                            target,
                                            delta,
                                        )
                                        assert twin[B0] == D
                                        assert (
                                            query(
                                                twin, lambda k, rule=rule: rule[k - 1]
                                            )
                                            == K
                                        )
                                        stats["strict ratio transfers"] += 1
                                    if D > max(e, B0, 1):
                                        u = b - (s - a - c)
                                        assert D >= e + u and u >= 1
                                        P = e * u / (gamma + (4 - share) * u / 4)
                                        assert K <= D - 1 + ceil(P)
                                    stats["interpolation checks"] += 1
    print(dict(stats))
    assert (
        stats["effect multisets"] == 8007
        and stats["positive target problems"] == 218400
    )
    assert stats["nondecreasing rule checks"] == 1292175


def zero_example():
    # N=e=20, the first two visible wins also win under masked review.
    visible = (0,) + (1,) * 19
    floors95 = [floors(visible, k)[1] for k in range(1, 21)]
    fixed = [quota([v - min(2, B) for v in floors95], 0) for B in range(1, 21)]
    equal = quota([v - min(k, 2) for k, v in enumerate(floors95, 1)], 0)
    assert fixed == [1] + [3] * 19 and equal == 3
    print("Zero target example verified")


if __name__ == "__main__":
    test(6)
    zero_example()
