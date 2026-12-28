"""Sharp finite-batch loss risk of the randomized priority rule.

All arithmetic uses integers or exact fractions. The two sources of
randomness are sampling empty histories or retaining old reviews, never
a random label or a model draw. The threshold protects each quota
separately, and includes ties in the nondegradation event.
"""

from fractions import Fraction


def choices(n, limit):
    """C(n,k) for k=0,...,limit, including zeros above n."""
    assert n >= 0
    values = [1]
    for k in range(1, limit + 1):
        values.append(values[-1] * (n + 1 - k) // k)
    return values


def at_most_e(positive, zero, negative, wins):
    """All lower-tail probabilities in quadratic arithmetic work."""
    e = positive + zero + negative
    total, pos, neg, flat = [choices(x, e) for x in (e, positive, negative, zero)]
    # For K>wins the required score is constant. First count the failing
    # subsets of j nonzero terms, then fill out a K-subset with zeros.
    bad = [sum(pos[i] * neg[j - i] for i in range(j + 1) if 2 * i - j < wins) for j in range(e + 1)]
    return [
        Fraction(
            total[k] - pos[k] if k <= wins else sum(bad[j] * flat[k - j] for j in range(k + 1)),
            total[k],
        )
        for k in range(e + 1)
    ]


class Risk:
    """Worst probability that T_K loses to a precommitted I/M schedule."""

    def __init__(self, budget, negative):
        self.batch = x = budget
        self.n, self.e, self.a, self.b = x.n, x.e, x.g_empty, x.g_other
        self.r = x.n - x.e - x.loss_other
        self.need = x.s - self.a + 1
        self.horizon = h = x.e - self.a
        pos = x.s + negative
        zero = x.e - pos - negative
        assert min(pos, zero, negative, self.a, self.b, x.loss_other, h, self.r - self.b) >= 0
        self.early = at_most_e(pos, zero, negative, self.a + self.b)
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
        """One exact quota query after preprocessing."""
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
    """Minimal positive persistent quota meeting both criteria, or None.

    This is an offline calculation on a scored panel. A scalar quota
    fraction does not carry its guarantees to another panel.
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
