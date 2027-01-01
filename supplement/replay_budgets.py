"""Reproduce the two-budget tables, frozen queues and perturbations from counts.

Optionally pass the EviRoute path to verify the two extra aggregate inputs
against the archived predictions and action outcomes at revision 1ebe129.
"""

import csv
import random
import sys
from collections import Counter, defaultdict
from functools import lru_cache
from math import ceil
from pathlib import Path

from check import Counts, distribution, key, read, threshold
from frontier import frontier, query

BASE = Path(__file__).resolve().parent
BATCHES = [
    ("bird", "32B"),
    ("bird", "Gemma31B"),
    ("spider", "32B"),
    ("spider", "Gemma31B"),
]
WIDTHS = ["6x24", "4x12", "2x8", "1x4"]
EXAMPLE = ("spider", "32B", "2x8")


def tables(name):
    lines = (BASE.parent / "tables" / (name + ".tex")).read_text().splitlines()
    return [
        [t.strip().strip("$") for t in s.rstrip("\\").split("&")]
        for s in lines
        if "&" in s
    ]


def to_int(s):
    return None if s == r"\infty" else int(s)


def sum_counts(group):
    return Counts(*map(sum, zip(*group)))


def diagonal(f):
    return query(f, lambda k: k)


def front(x, c=17):
    return frontier(x.N, x.p, x.z, x.ell, x.a, x.b, x.loss_other, c)


@lru_cache(1024)
def triple(x):
    f = front(x)
    return tuple(k if k <= x.N else None for k in (f[121], f[x.e], diagonal(f)))


def archived(root, totals):
    sys.path.insert(0, str(root))
    from studies.repair_e16 import frontier as fr

    pred = {tuple(r[:4]): r[4] for r in fr.ev.records(fr.HERE / "data/masked.jsonl.gz")}
    plans, patterns = [], Counter()
    for p, m in BATCHES:
        wide = totals[p, m, WIDTHS[0]]
        rows = fr.histories(p, m, pred)
        order = sorted(
            (r for r in rows if r["score"] > 0), key=lambda r: (-r["score"], r["idx"])
        )
        for anchor, cap in [("wide", diagonal(front(wide))), ("empty", wide.e)]:
            plan = order[:cap]
            wins = sum(r["d"] for r in plan if r["E"])
            pool = Counter(r["d"] for r in plan if not r["E"])
            plans.append(
                [p, m, anchor, cap, len(plan), wins, pool[1], pool[0], pool[-1]]
            )
        if (p, m) == EXAMPLE[:2]:
            for r in rows:
                visible = int(r["caps"][EXAMPLE[2]][1]) if r["E"] else -1
                patterns[(int(r["E"]), r["I"], r["M"], visible)] += 1
    return {
        "plans": [
            [
                "panel",
                "model",
                "anchor",
                "cap",
                "used",
                "inside",
                "wins",
                "ties",
                "losses",
            ],
            *plans,
        ],
        "patterns": [
            ["empty", "stop", "masked", "visible", "count"],
            *[list(row) + [n] for row, n in sorted(patterns.items())],
        ],
    }


def check_caps(totals):
    tab = tables("caps")
    sweep = defaultdict(Counter)
    n = 0
    for p, m in BATCHES:
        B = diagonal(front(totals[p, m, WIDTHS[0]]))
        for width in WIDTHS:
            x = totals[p, m, width]
            strict = front(x, 1)
            assert [strict[x.e], diagonal(strict)] == list(map(to_int, tab[n][10:12]))
            F = front(x)
            values = [j if j <= x.N else None for j in (F[x.e], F[B], diagonal(F))]
            assert values == list(map(to_int, tab[n][-3:]))
            n += 1
            for scale in [0.5, 1, 2, "17"]:
                c = 17 if scale == "17" else ceil(x.N * scale / 100)
                sweep[scale][int(c > x.L - x.b) + int(c > x.L)] += 1
    mat = [tuple(sweep[k][j] for j in range(3)) for k in [0.5, 1, 2, "17"]]
    assert mat == [(6, 9, 1), (5, 7, 4), (2, 5, 9), (5, 6, 5)]
    print("80 class quotas and percentage target counts agree", mat)


def check_plans(totals):
    tab = tables("queues")
    counts = defaultdict(Counter)
    for row in read("plans"):
        p, m, rule = row["panel"], row["model"], row["anchor"]
        B, used, inside, w, t, l = [
            int(row[k]) for k in ("cap", "used", "inside", "wins", "ties", "losses")
        ]
        wide = totals[p, m, WIDTHS[0]]
        assert B == (diagonal(front(wide)) if rule == "wide" else wide.e)
        incumbent = wide.stop_hits + inside + w - l
        scores = []
        for width in WIDTHS:
            x = totals[p, m, width]
            vals = [
                x.stop_hits + distribution(x.p, x.z, x.ell, k)[0]
                for k in range(1, x.e + 1)
            ]
            for k in range(x.e + 1, x.N + 1):
                vals.append(
                    x.stop_hits
                    + x.s
                    + distribution(w, t, l, min(k - x.e, w + t + l))[0]
                )
            scores.append(vals)
        H = scores[0][B - 1]
        Q = [threshold(v, c) for c in [incumbent + 17, H] for v in scores]
        if rule == "wide":
            assert [B, used, incumbent, H, scores[0][-1] - H] + Q == list(
                map(to_int, tab[BATCHES.index((p, m))][1:])
            )
        counts[rule]["relative"] += sum(k is not None for k in Q[1:4])
        counts[rule]["absolute"] += sum(k is not None for k in Q[5:8])
    assert counts["wide"] == {"relative": 8, "absolute": 3}
    assert counts["empty"] == {"relative": 8, "absolute": 1}
    print("Frozen queue results", dict(counts))


def check_flip(original):
    classes = {
        tuple(int(v[t]) for t in ["empty", "stop", "masked", "visible"]): int(
            v["count"]
        )
        for v in read("patterns")
    }

    def delta(k):
        e, i, m, q = k
        return (
            int(e and q > i),
            int(e and q == i),
            int(e and q < i),
            int(e and m > i),
            int(not e and m > i),
            int(not e and m < i),
        )

    def solve(rows):
        agg = [sum(n * delta(k)[j] for k, n in rows.items()) for j in range(6)]
        return Counts(original.N, *agg, 0, 0)

    assert solve(classes)[:7] == original[:7]
    outs = []
    for k, n in classes.items():
        for j in range(1, 4 if k[0] else 3):
            temp = Counter(classes)
            temp[k] -= 1
            key = list(k)
            key[j] = 1 - key[j]
            temp[tuple(key)] += 1
            outs.extend([triple(solve(temp))] * n)
    assert len(outs) == 2937
    assert [(min(t), max(t)) for t in zip(*outs)] == [
        (200, 210),
        (203, 214),
        (443, 748),
    ]
    print("Single-score perturbations", len(outs))


def check_draws(dat):
    seq = [dat[k] for k in sorted(dat)]
    rng = random.Random(20261229)
    draws = [triple(sum_counts(rng.choices(seq, k=len(seq)))) for _ in range(1000)]
    assert sum(x == (None,) * 3 for x in draws) == 301
    stats = []
    for col in zip(*draws):
        v = sorted(k for k in col if k is not None)
        assert len(v) == 699
        stats.append([v[ceil(q * len(v)) - 1] for q in [0.025, 0.5, 0.975]])
    assert stats == [[105, 188, 249], [104, 181, 288], [105, 313, 1447]]
    leave = {k: triple(sum_counts(x for j, x in dat.items() if j != k)) for k in dat}
    assert sorted(k for k, x in leave.items() if None in x) == ["art_1", "bakery_1"]
    finite = [v for v in leave.values() if None not in v]
    assert [(min(t), max(t)) for t in zip(*finite)] == [
        (179, 215),
        (168, 216),
        (305, 1276),
    ]
    print("Database draws, finite percentiles", stats, "finite omissions", len(finite))


def main():
    grouped = defaultdict(dict)
    for r in read("counts"):
        grouped[key(r)][r["db"]] = Counts(*(int(r[t]) for t in Counts._fields))
    totals = {k: sum_counts(z.values()) for k, z in grouped.items()}
    if len(sys.argv) > 1:
        for name, rows in archived(Path(sys.argv[1]).resolve(), totals).items():
            file = BASE / "data" / (name + ".csv")
            with file.open(newline="") as stream:
                assert list(csv.reader(stream)) == [list(map(str, r)) for r in rows]
            print("Archived histories agree with", file.name)
    check_caps(totals)
    check_plans(totals)
    check_flip(totals[EXAMPLE])
    check_draws(grouped[EXAMPLE])


if __name__ == "__main__":
    main()
