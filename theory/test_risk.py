"""Validate uniform and fixed-schedule shortfall probabilities by enumeration."""

from bisect import bisect_left
from fractions import Fraction
from itertools import combinations as choose, combinations_with_replacement as multi, product
from math import comb

from risk import Risk, fixed_risk, joint_quota, protected_plan, target_phase
from transfer import Budget

TOLERANCES = (0, Fraction(1, 20), Fraction(1, 2), 1)


def draws(effects, k, inside, planned):
    """Enumerate the score change by keeping every possible subset of calls."""
    e = len(effects)
    previous = inside + sum(planned)
    if k <= e:
        return sorted(sum(draw) - previous for draw in choose(effects, k))
    keep = min(k - e, len(planned))
    base = sum(effects) - previous
    return sorted(base + sum(draw) for draw in choose(planned, keep))


def brute(effects, a, other, k):
    """Maximize each failure count over every outside schedule and inside win count.

    A scheduled inside loss or tie can be replaced by stopping, which leaves
    the changed schedule identical and weakly increases the old score.
    """
    numerators = [0] * (k + 2)
    denominators = [1] * (k + 2)
    for m in range(min(k, len(other)) + 1):
        for planned in choose(other, m):
            for inside in range(min(a, k - m) + 1):
                values = draws(effects, k, inside, planned)
                for target in range(k + 2):
                    num = bisect_left(values, target)
                    if num * denominators[target] > numerators[target] * len(values):
                        numerators[target] = num
                        denominators[target] = len(values)
    return [Fraction(p, q) for p, q in zip(numerators, denominators)]


def check_target(x, negative, target, expected):
    alg = Risk(x, negative, target=target)
    assert expected == [alg.loss(k) for k in range(x.n + 1)], (x, negative, target)
    assert all(left >= right for left, right in zip(expected[x.e :], expected[x.e + 1 :]))
    for alpha in TOLERANCES:
        first = next((k for k in range(1, x.n + 1) if max(expected[k:]) <= alpha), None)
        assert alg.threshold(alpha) == first
        if alpha < 1 and x.n:
            assert (first is not None) == (x.s - x.g_empty >= target)
            if target:
                phase = (
                    "infeasible" if first is None else "examples" if first <= x.e else "retention"
                )
                assert target_phase(x, target) == phase


def check(limit):
    cases = queries = strict = 0
    for n in range(limit + 1):
        for e in range(n + 1):
            for effects in multi([-1, 0, 1], e):
                negative = effects.count(-1)
                for a in range(e - negative + 1):
                    for other in multi([-1, 0, 1], n - e):
                        x = Budget(n, e, sum(effects), a, other.count(1), other.count(-1))
                        all_risks = [brute(effects, a, other, k) for k in range(n + 1)]
                        losses = [row[0] for row in all_risks]
                        check_target(x, negative, 0, losses)
                        for u in range(n + 1):
                            # The enumerator uses U_K+1, the algorithm the constant U+1.
                            expected = [r[min(k, u) + 1] for k, r in enumerate(all_risks)]
                            # A fixed target c=u+1 has the same worst risk as min(k,u)+1.
                            assert all(expected[k] == 1 for k in range(u + 1))
                            check_target(x, negative, u + 1, expected)
                            if x.s - a <= u:
                                assert min(expected) >= Fraction(1, 2)
                            strict += n + 1
                        if n <= 6:
                            for u in (0, n // 2, n):
                                valid = [
                                    lo > hi and losses[k] <= Fraction(1, 20)
                                    for k, lo, hi in x.scan(u)
                                ]
                                first = next((k for k in range(1, n + 1) if all(valid[k:])), None)
                                assert joint_quota(x, negative, u) == first
                        cases += 1
                        queries += n + 1
    print(
        cases,
        "configurations,",
        queries,
        "quotas,",
        strict,
        "quota and U pairs, 4 levels, all exact",
    )


def counts(seq):
    return seq.count(1), seq.count(0), seq.count(-1)


def check_fixed(limit):
    ordinary = strict = 0
    for n in range(limit + 1):
        for e in range(n + 1):
            for effects in multi([-1, 0, 1], e):
                for m in range(n - e + 1):
                    for planned in multi([-1, 0, 1], m):
                        for k in range(m, n + 1):
                            # A masked rescue requires I to be wrong. A masked
                            # loss requires I to be right.
                            lower = -min(k - m, e - effects.count(1))
                            upper = min(k - m, e - effects.count(-1))
                            for inside in range(lower, upper + 1):
                                outcomes = draws(effects, k, inside, planned)
                                for target in range(k + 2):
                                    prob = fixed_risk(
                                        counts(effects), k, inside, counts(planned), target=target
                                    )
                                    assert prob == Fraction(
                                        bisect_left(outcomes, target), len(outcomes)
                                    )
                                    ordinary += target == 0
                                    strict += target > 0
    print(ordinary, "fixed schedules,", strict, "positive targets, all exact")


def check_examples():
    # One spoiling call gives a temporary 95% pass, then a 90% pass.
    # Even a sample containing the spoiler must win from three slots on.
    transient = Risk(Budget(20, 20, 18, 0, 0, 0), 1, target=1)
    assert [transient.loss(k) for k in (1, 2, 3)] == [Fraction(1, 20), Fraction(1, 10), 0]
    assert transient.threshold() == 3

    # The half bound is sharp. One of the two empty answers can be fixed,
    # and the other is correct until the new review spoils it.
    tight = Risk(Budget(2, 2, 0, 0, 0, 0), 1, target=1)
    assert tight.loss(1) == Fraction(1, 2)
    assert tight.threshold() is None

    # A specific incumbent can lose a hit and the new schedule can gain one
    # on another request, giving two extra hits with just one slot.
    assert fixed_risk((1, 0, 0), 1, 0, (0, 0, 1), target=2) == 0
    assert fixed_risk((1, 0, 0), 1, 0, (0, 0, 1), target=3) == 1

    # Spider Qwen at 2x8. The displaced subset has 104 draws, and the
    # old schedule can put all 15 outside rescues in its pool.
    batch = Budget(1406, 125, 43, 21, 15, 11)
    assert batch.lower(281) == 16 and batch.lower(282) == Fraction(1394, 87)
    assert Risk(batch, 3).threshold() == 112
    advantage = Risk(batch, 3, target=17)
    assert advantage.threshold() == 560
    for k in (281, 282, 559, 560):
        numerator = sum(comb(15, i) * comb(k - 36, 104 - i) for i in range(6, 16))
        assert advantage.loss(k) == Fraction(numerator, comb(k - 21, 104))

    for invalid in (-1, 0.5):
        try:
            Risk(batch, 3, target=invalid)
        except ValueError:
            continue
        raise AssertionError("invalid target accepted")

    for inside, outside, target in (
        (0, (0, 0, 0), -1),  # Negative target
        (-1, (0, 0, 0), 0),  # I cannot lose a hit if Q already rescued it
        (1, (1, 0, 0), 0),  # Two reviews under one slot
        (0, (0, -1, 0), 0),  # Negative count
    ):
        try:
            fixed_risk((1, 0, 0), 1, inside, outside, target=target)
        except ValueError:
            continue
        raise AssertionError("invalid fixed-schedule input accepted")


def check_guard():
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
    if not __debug__:
        raise SystemExit("Use Python with assertions enabled")
    check_guard()
    check_examples()
    check_fixed(6)
    check(8)
