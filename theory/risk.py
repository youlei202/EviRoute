"""Sharp shortfall probabilities of the randomized priority rule.

All arithmetic uses integers or exact fractions. The two sources of
randomness are sampling empty histories or retaining old reviews, never
a random label or a model draw. The threshold protects each quota
separately. A target of zero permits ties with the old schedule.
A target of U + 1 tests strict advantage over the field loss bound
when taking the worst case over all schedules.
"""

from fractions import Fraction


def choices(n, limit):
    """C(n,k) for k=0,...,limit, including zeros above n."""
    assert n >= 0
    values = [1]
    for k in range(1, limit + 1):
        values.append(values[-1] * (n + 1 - k) // k)
    return values


def at_most_e(positive, zero, negative, wins, target=0):
    """All lower-tail probabilities in quadratic arithmetic work."""
    e = positive + zero + negative
    total, pos, neg, flat = [choices(x, e) for x in (e, positive, negative, zero)]
    # For K>wins the required score is constant. First count the failing
    # subsets of j nonzero terms, then fill out a K-subset with zeros.
    bad = [
        sum(pos[i] * neg[j - i] for i in range(j + 1) if 2 * i - j < wins + target)
        for j in range(e + 1)
    ]
    # Through K=wins, the incumbent can earn K. Even an all-positive
    # draw falls short when the change must gain at least one answer.
    return [
        Fraction(
            total[k] - (pos[k] if target == 0 else 0)
            if k <= wins
            else sum(bad[j] * flat[k - j] for j in range(k + 1)),
            total[k],
        )
        for k in range(e + 1)
    ]


def _below(plus, zero, minus, draw, cutoff):
    """Probability that a uniform subset of signed unit gains sums below cutoff."""
    if min(draw, plus) - max(0, draw - plus - zero) < cutoff:
        return Fraction(1)
    if max(0, draw - minus - zero) - min(draw, minus) >= cutoff:
        return Fraction(0)
    pos, flat, neg = (choices(size, draw) for size in (plus, zero, minus))
    count = sum(
        neg[j]
        * sum(
            pos[i] * flat[draw - j - i]
            for i in range(max(0, draw - zero - j), min(plus, draw - j, cutoff + j - 1) + 1)
        )
        for j in range(max(0, draw - plus - zero), min(minus, draw) + 1)
    )
    return Fraction(count, choices(plus + zero + minus, draw)[draw])


def fixed_risk(effects, k, inside, outside, *, target=0):
    """Exact probability of a gain below target for one feasible I/M schedule.

    effects counts Q-I gains (+1, 0, -1) on all empty agreements. inside
    sums M-I on the incumbent's selected empty agreements. outside counts
    M-I gains (+1, 0, -1) on the other selected calls. To test strict
    advantage use target=min(k, U)+1 for a specified schedule.
    """
    positive, zero, negative = effects
    wins, ties, losses = outside
    e, m = positive + zero + negative, wins + ties + losses
    if not isinstance(target, int) or target < 0:
        raise ValueError("target must be a nonnegative integer")
    # A Q rescue certifies I was wrong, and a Q loss certifies I was right.
    # This bounds the old schedule's possible losses and wins on E.
    if min(positive, zero, negative, wins, ties, losses) < 0 or not (
        -min(e - positive, k - m) <= inside <= min(e - negative, k - m)
    ):
        raise ValueError("infeasible counts or schedule")
    if k <= e:
        return _below(positive, zero, negative, k, target + inside + wins - losses)
    # With all empty agreements covered, only dropped outside gains
    # are random. Negate them to use the same lower tail.
    return _below(losses, ties, wins, max(0, m - (k - e)), target + inside - (positive - negative))


def target_phase(budget, target):
    """Classify a positive uniform gain target for any persistent risk limit below one.

    With e empty agreements, "examples" means K <= e suffices. "retention"
    means that the guarantee needs space for old reviews after covering E.
    """
    if not isinstance(target, int) or target <= 0:
        raise ValueError("expected a positive integer gain")
    full = budget.s - budget.g_empty
    if target > full:
        return "infeasible"
    if target > full - budget.g_other:
        return "retention"
    return "examples"


class Risk:
    """Worst probability of gaining fewer than target hits over any I/M schedule."""

    def __init__(self, budget, negative, *, target=0):
        if not isinstance(target, int) or target < 0:
            raise ValueError("target must be a nonnegative integer")
        self.target = target
        self.batch = x = budget
        self.n, self.e, self.a, self.b = x.n, x.e, x.g_empty, x.g_other
        self.r = x.n - x.e - x.loss_other
        self.need = x.s - self.a - target + 1
        self.horizon = h = x.e - self.a
        pos = x.s + negative
        zero = x.e - pos - negative
        assert min(pos, zero, negative, self.a, self.b, x.loss_other, h, self.r - self.b) >= 0
        self.early = at_most_e(pos, zero, negative, self.a + self.b, target)
        self.tails = []
        # tails[d][u] counts d-subsets of the r nonnegative outside
        # gains whose sum is at least u. An extra entry is always zero.
        if 0 < self.need <= self.b:
            good, flat = choices(self.b, h), choices(self.r - self.b, h)
            for d in range(h + 1):
                row = [0] * (d + 2)
                for i in range(d, -1, -1):
                    row[i] = row[i + 1] + good[i] * flat[d - i]
                self.tails.append(row)

    def loss(self, k):
        """Maximum probability of a shortfall at quota k after preprocessing."""
        if not 0 <= k <= self.n:
            raise ValueError("quota out of range")
        if k <= self.e:
            return self.early[k]
        if self.need <= 0:
            return Fraction(1)
        if self.need > self.b:
            return Fraction(0)
        t, h = k - self.e, min(k - self.a, self.n - self.e)
        if h - t < self.need:
            return Fraction(0)
        m = min(h, self.r)
        best = Fraction(0)
        # Uniformly dropping d calls from a nonnegative prefix. Larger
        # prefixes up to r stochastically dominate smaller ones.
        if m - t >= self.need:
            d = m - t
            den = choices(m, d)[d]
            if m == self.r:
                best = Fraction(self.tails[d][self.need], den)
            else:
                good = choices(min(m, self.b), d)
                flat = choices(max(0, m - self.b), d)
                best = Fraction(sum(good[i] * flat[d - i] for i in range(self.need, d + 1)), den)
        if best == 1:
            return best
        # For a longer prefix, condition on the number j of negative
        # terms in the d-subset. No subset ever drops more than e-a calls.
        for m in range(max(t + self.need, self.r + 1), h + 1):
            d = m - t
            harm = choices(m - self.r, d)
            top = sum(
                harm[j] * self.tails[d - j][self.need + j]
                for j in range(min(m - self.r, (d - self.need) // 2) + 1)
            )
            best = max(best, Fraction(top, choices(m, d)[d]))
        return best

    def threshold(self, limit=Fraction(1, 20)):
        """First positive K with risk <= limit separately at all quotas >= K."""
        if not 0 <= limit <= 1:
            raise ValueError("invalid risk limit")
        if not self.n or self.loss(self.n) > limit:
            return None
        if self.early[-1] <= limit:
            return 1 + max((k for k, p in enumerate(self.early) if p > limit), default=0)
        # Beyond e, increasing K cannot increase the sharp risk.
        low, high = self.e, self.n
        while high - low > 1:
            mid = (low + high) // 2
            if self.loss(mid) <= limit:
                high = mid
            else:
                low = mid
        return high


def joint_quota(budget, negative, upper, limit=Fraction(1, 20)):
    """First persistent quota meeting expectation and nondegradation criteria.

    For high-probability strict advantage, use
    Risk(budget, negative, target=upper+1).threshold(limit).
    """
    crossing = next((k for k, lo, hi in budget.scan(upper) if lo > hi), None)
    safe = Risk(budget, negative).threshold(limit)
    return max(crossing, safe) if crossing is not None and safe is not None else None


def protected_plan(empty, scheduled, quota):
    """Retain the incumbent when full coverage would displace a planned nonempty review.

    No labels are used. Relative to the incumbent the conditional lower bound
    is L for the full override, zero on fallback. Only a batch with L>=0
    therefore has a blanket nondegradation guarantee for this guard.
    """
    if len(empty) != len(scheduled) or not 0 <= quota <= len(empty):
        raise ValueError("invalid schedule or quota")
    if any(v not in ("I", "M") for v in scheduled) or scheduled.count("M") > quota:
        raise ValueError("expected a feasible I/M schedule")
    required = sum(e or v == "M" for e, v in zip(empty, scheduled))
    if required > quota:
        return list(scheduled)
    return ["Q" if e else v for e, v in zip(empty, scheduled)]
