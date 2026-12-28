"""Check the exact risk against enumeration, with no dominance shortcuts."""

from fractions import Fraction
from itertools import combinations as choose
from math import comb

from risk import Risk, joint_quota, protected_plan
from transfer import Budget


def brute(effects, a, other, k):
    e = len(effects)
    if k <= e:
        target = min(k, a + other.count(1))
        return Fraction(sum(sum(t) < target for t in choose(effects, k)), comb(e, k))
    best = Fraction(0)
    for m in range(min(k, len(other)) + 1):
        for planned in choose(other, m):
            for inside in range(min(a, k - m) + 1):
                # Include every scheduled subset, every feasible number of
                # inside wins and every possible retention sample.
                drop = max(0, m - k + e)
                loss = sum(sum(effects) < inside + sum(c) for c in choose(planned, drop))
                best = max(best, Fraction(loss, comb(m, drop)))
    return best


def check(limit):
    from itertools import combinations_with_replacement

    cases = queries = 0
    for n in range(limit + 1):
        for e in range(n + 1):
            for effects in combinations_with_replacement([-1, 0, 1], e):
                for a in range(e - effects.count(-1) + 1):
                    for other in combinations_with_replacement([-1, 0, 1], n - e):
                        x = Budget(n, e, sum(effects), a, other.count(1), other.count(-1))
                        alg = Risk(x, effects.count(-1))
                        expected = [brute(effects, a, other, k) for k in range(n + 1)]
                        assert expected == [alg.loss(k) for k in range(n + 1)], (effects, x)
                        assert all(l >= r for l, r in zip(expected[e:], expected[e + 1 :]))
                        for alpha in (0, Fraction(1, 20), Fraction(1, 2), 1):
                            start = next(
                                (k for k in range(1, n + 1) if max(expected[k:]) <= alpha), None
                            )
                            assert alg.threshold(alpha) == start
                        if n <= 6:
                            for u in (0, n // 2, n):
                                valid = [
                                    lo > hi and expected[k] <= Fraction(1, 20)
                                    for k, lo, hi in x.scan(u)
                                ]
                                first = next((k for k in range(1, n + 1) if all(valid[k:])), None)
                                assert joint_quota(x, effects.count(-1), u) == first
                        cases += 1
                        queries += n + 1
    print(cases, "configurations,", queries, "quotas, 4 levels, all exact")


def check_guard():
    from itertools import product

    for n in range(6):
        for old in product(("I", "M"), repeat=n):
            for mask in product((False, True), repeat=n):
                for k in range(old.count("M"), n + 1):
                    full = ["Q" if z else v for z, v in zip(mask, old)]
                    plan = protected_plan(mask, old, k)
                    assert sum(a != "I" for a in plan) <= k
                    assert plan == (full if n - full.count("I") <= k else list(old))
    for mask, old, k in (([True], ["C"], 1), ([True], ["M"], 0), ([], ["I"], 0), ([], [], 1)):
        try:
            protected_plan(mask, old, k)
        except ValueError:
            continue
        raise AssertionError("invalid input accepted")


if __name__ == "__main__":
    check_guard()
    check(8)
