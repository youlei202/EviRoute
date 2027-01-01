"""Exact quota frontier (main paper, Sections 3–5). Python 3.12, standard library.

The output at index B is the persistent quota for an old cap B.
N+1 is the infeasible sentinel. Signed effects are measured relative to stopping.
"""

from fractions import Fraction
from functools import lru_cache


def row(n):
    """Binomial row in O(n) arithmetic operations."""
    values = [1]
    for k in range(1, n + 1):
        values.append(values[-1] * (n + 1 - k) // k)
    return values


def at(values, k):
    return values[k] if 0 <= k < len(values) else 0


@lru_cache(maxsize=256)
def early(p, z, loss, tol):
    """Suffix minima of the lower score floors before coverage."""
    groups = {v: n for v, n in [(1, p), (0, z), (-1, loss)] if n}
    e = p + z + loss
    size = row(e)
    floors = [0]
    excl = {v: {0: 1} for v in groups}
    for k in range(1, e + 1):
        counts = {}
        for x in range(-k, k + 1):
            n = sum(g * excl[v].get(x - v, 0) for v, g in groups.items())
            if n:
                counts[x] = n // k
        assert sum(counts.values()) == size[k]
        seen = 0
        for x in range(-k, k + 1):
            seen += counts.get(x, 0)
            if seen * tol.denominator > size[k] * tol.numerator:
                floors.append(x)
                break
        for v in groups:
            prev = excl[v]
            excl[v] = {x: n - prev.get(x - v, 0) for x, n in counts.items()}
    for k in range(e - 1, 0, -1):
        floors[k] = min(floors[k + 1], floors[k])
    return tuple(floors)


def retentions(b, r, w, u, tol):
    """Generate the required number of retentions for every nonempty prefix."""
    if u > b:
        for _ in range(r + w):
            yield 0
        return
    assert 1 <= u <= b <= r
    wins = row(b)
    for m in range(1, b + 1):
        yield max(0, m - u + 1)
    t = b - u + 1
    prev_d = u
    total = bad = wins[u]
    extra = 1
    for m in range(b + 1, r + 1):
        d = m - t
        assert d - prev_d in (0, 1)
        if m > b + 1:
            n = m - b - 1
            extra = extra * n // (n - (d - u) if d == prev_d else d - u)
        mark = u * wins[u] * extra
        if d == prev_d:
            bad = (m * bad - mark) // (m - d)
            total = m * total // (m - d)
        else:
            bad = (m * bad + mark) // d
            total = m * total // d
        assert 0 <= bad <= total
        t += bad * tol.denominator > total * tol.numerator
        prev_d = d
        yield t
    if not w:
        return
    # The first column counts subsets of r nonnegative entries with >=u wins.
    ties = row(r - b)
    first = [0]
    for k in range(1, r + 1):
        mark = u * wins[u] * at(ties, k - u)
        first.append(((r - k + 1) * first[-1] + mark) // k)
    assert first[prev_d] == bad
    lo, hi = max(0, prev_d - w), min(r, prev_d + w)
    band = [first[lo : hi + 1]]
    for j in range(w):
        v = u + j
        band.append(
            [band[j][k - lo] - at(wins, v) * at(ties, k - v) for k in range(lo, hi + 1)]
        )
    for h in range(1, w + 1):
        m = r + h
        d = m - t
        assert d - prev_d in (0, 1)
        total = m * total // (m - d if d == prev_d else d)
        bad = sum(n * at(band[j], d - j - lo) for j, n in enumerate(row(h)))
        assert 0 <= bad <= total
        t += bad * tol.denominator > total * tol.numerator
        prev_d = d
        yield t


def frontier(N, p, z, ell, a, b, loss_other, c, tol=Fraction(1, 20)):
    """Input names correspond to the columns in data/counts.csv, summed by setting."""
    e, s, w = p + z + ell, p - ell, loss_other
    r = N - e - w
    if (
        N < 1
        or min(p, z, ell, a, b, w, c) < 0
        or a > e
        or b > r
        or not isinstance(tol, Fraction)
        or not 0 <= tol < 1
    ):
        raise ValueError("Invalid effects or failure tolerance")
    floors = early(p, z, ell, tol)
    thresholds = [N + 1] * (N + 1)
    first = 1
    for B in range(N + 1):
        req = c + min(B, a + b)
        if req > s:
            break
        while first <= e and floors[first] < req:
            first += 1
        thresholds[B] = first
    if s - a >= c:
        u = s - a - c + 1
        for m, t in enumerate(retentions(b, r, w, u, tol), 1):
            if t:
                thresholds[a + m] = e + t
        for B in range(a + N - e + 1, N + 1):
            thresholds[B] = thresholds[B - 1]
    return thresholds


def query(F, rule):
    """Any nondecreasing cap rule. Scan down to the last failing index."""
    for k in range(len(F) - 1, 0, -1):
        if F[rule(k)] > k:
            return k + 1
    return 1


def interpolate(F, original, pct):
    if not (0 <= original < len(F) and isinstance(pct, int) and 0 <= pct <= 100):
        raise ValueError("Invalid original cap or percentage")
    return query(F, lambda k: ((100 - pct) * original + pct * k) // 100)
