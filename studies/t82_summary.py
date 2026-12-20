"""T8.2 fixed-request wall times. Input order preserves the cold first request."""

from itertools import product
from statistics import median

SEEDS = (11, 23, 47)
ROUNDS = range(1, 16)
MS = 1_000_000


def _grid(rows, plans):
    if (
        not all(isinstance(p, str) and p for p in plans)
        or len(plans) != len(set(plans))
        or not {"direct", "online"} <= set(plans)
    ):
        raise ValueError("invalid plan list")
    timings, sequences = {}, {}
    cold = {str(s): {} for s in SEEDS}
    for row in rows:
        s, q, p, i = (row.get(k) for k in ("seed", "seq", "plan", "rep"))
        key = (s, q, p, i)
        access, ns = row.get("access"), row.get("ns")
        if (
            type(s) is not int
            or s not in SEEDS
            or type(i) is not int
            or i not in range(-1, 16)
            or p not in plans
            or not all(isinstance(x, str) and x for x in (q, access))
            or not isinstance(ns, list)
            or not 1 <= len(ns) <= 3
            or not all(type(x) is int and x >= 0 for x in ns)
        ):
            raise ValueError(f"invalid timing record {key}")
        if row.get("ok") is not True:
            raise ValueError(f"unverified evidence {key}")
        if key in timings:
            raise ValueError(f"duplicate record {key}")
        meta = (access, len(ns))
        if sequences.setdefault(q, meta) != meta:
            raise ValueError(f"inconsistent access or request count for {q}")
        timings[key] = ns
        if i == -1:
            cold[str(s)].setdefault(p, ns[0] / MS)
    if not sequences:
        raise ValueError("empty panel")
    for key in product(SEEDS, sequences, plans, range(-1, 16)):
        if key not in timings:
            raise ValueError(f"missing record {key}")
    return timings, sequences, cold


def summarize(rows, plans):
    """Require every observed sequence in each cell. Caller pins the full roster."""
    ns, sequences, cold = _grid(rows, plans)
    fixed = [p for p in plans if p != "online"]
    last = max(n for _, n in sequences.values())
    lengths = range(1, 1 + last)
    # Median of cumulative times, never the sum of marginal medians.
    per_process = {
        (s, q, p, k): median(sum(ns[s, q, p, i][:k]) for i in ROUNDS)
        for s, q, p, k in product(SEEDS, sequences, plans, lengths)
    }
    per_sequence = {
        (q, p, k): median(per_process[s, q, p, k] for s in SEEDS)
        for q, p, k in product(sequences, plans, lengths)
    }

    def panel(keys):
        prefixes = {
            p: [sum(per_sequence[q, p, k] for q in keys) for k in lengths]
            for p in plans
        }
        totals = {p: v[-1] for p, v in prefixes.items()}
        processes = {
            str(s): {p: sum(per_process[s, q, p, last] for q in keys) for p in plans}
            for s in SEEDS
        }
        comparisons = {}
        for p in fixed:
            deltas = [v["online"] - v[p] for v in processes.values()]
            saved = totals[p] - totals["online"]
            comparisons[p] = {
                "saved_ms": saved / MS,
                "saved_pct": 100 * saved / totals[p] if totals[p] else None,
                "process_reversal": min(deltas) < 0 < max(deltas),
            }
        return {
            "sequences": len(keys),
            "requests": sum(sequences[q][1] for q in keys),
            "totals_ms": {p: v / MS for p, v in totals.items()},
            "first_ms": {p: v[0] / MS for p, v in prefixes.items()},
            "prefix_ms": {p: [x / MS for x in v] for p, v in prefixes.items()},
            "process_totals_ms": {
                s: {p: v / MS for p, v in vals.items()} for s, vals in processes.items()
            },
            "fastest_fixed": min(fixed, key=totals.get),
            "online_vs": comparisons,
        }

    levels = sorted({a for a, _ in sequences.values()})
    return {
        **panel(list(sequences)),
        "cold_first_ms": cold,
        "by_access": {
            a: panel([q for q, (level, _) in sequences.items() if level == a])
            for a in levels
        },
    }
