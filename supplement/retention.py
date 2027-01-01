"""Reproduce the selector, retention-order and incremental token comparisons.

Python 3.12 standard library. Run without options to verify all paper rows.
With --source PATH, recover the inputs from the companion EviRoute histories.
With --export PATH, write a separate directory tree instead of checking files.
"""

import argparse
import gzip
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from itertools import accumulate, combinations, pairwise, product
from math import comb
from pathlib import Path

from audit_frontier import quantile
from check import Counts, key, read
from frontier import frontier, query
from queue_audit import GROUPS, histories, output_csv
from replay_budgets import WIDTHS, sum_counts

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "supplement/data"
LABELS = [
    "BIRD Qwen",
    "BIRD Gemma",
    "Spider Qwen",
    "Spider Gemma",
    "Reserved Qwen",
    "Reserved Gemma",
]
RANKS = "supplement/data/win_positions.csv"
COSTS = "supplement/data/token_counts.csv"
LEVEL = Fraction(19, 20)


def archive(root):
    sys.path.insert(0, str(root.resolve()))
    from studies.repair_e16 import frontier as fr

    pred = {tuple(r[:4]): r[4] for r in fr.ev.records(fr.HERE / "data/masked.jsonl.gz")}
    ranks = []
    for group in GROUPS:
        rows = fr.histories(*group, pred)
        outside = sorted(
            (z for z in rows if not z["E"]), key=lambda z: (-z["score"], z["idx"])
        )
        ranks.extend((*group, j) for j, z in enumerate(outside, 1) if z["d"] == 1)
    assert not pred
    # Bag identifiers are local to a history. Only the reference key crosses histories.
    for panel, expected in (("bird", (1570, 211)), ("spider", (967, 132))):
        groups, marked = set(), set()
        for model in ("32B", "Gemma31B"):
            with gzip.open(
                root / f"paper/data/{panel}_{model}.jsonl.gz", "rt"
            ) as source:
                for r in map(json.loads, source):
                    if "pair" not in r:
                        continue
                    key = (r["db"], r["verified_group"])
                    groups.add(key)
                    ans = r["pair"]["answers"]
                    first = ans["I"][0]
                    if first != ans["M"][0] or (
                        r["pool"][0][2] == 0 and first != ans["Q"][0]
                    ):
                        marked.add(key)
        assert (len(groups), len(marked)) == expected
        print(panel, "reference groups", len(groups), "marked", len(marked))
    costs = Counter()
    with gzip.open(root / "paper/data/spider_32B.jsonl.gz", "rt") as source:
        for record in map(json.loads, source):
            if "pair" not in record:
                continue
            arm = "Q" if record["pool"][0][2] == 0 else "M"
            a = record["pair"]["answers"]
            costs[arm, a[arm][2] - a["I"][2]] += 1
    return {
        RANKS: output_csv(["panel", "model", "outside_win_rank"], ranks),
        COSTS: output_csv(
            ["arm", "tokens", "count"], [(*k, v) for k, v in sorted(costs.items())]
        ),
    }


def cost_bounds():
    arms = defaultdict(list)
    for r in read("token_counts"):
        arms[r["arm"]].extend([int(r["tokens"])] * int(r["count"]))
    assert len(arms["Q"]) == 125 and len(arms["M"]) == 1281
    high = sum(sorted(arms["Q"])[-121:])
    low = sum(sorted(arms["M"])[:435])
    assert (high, low) == (242190, 356608)
    print("Incremental tokens: wide upper bound", high, "masked lower bound", low)


def equal_capacity_example():
    for m, target in [(92, 0.999781), (145, 0.815268)]:
        ways = sum(comb(26, j) * comb(m - 26, 53 - j) for j in range(8, 27))
        assert round(ways / comb(m, 53), 6) == target


def ordered_loss(a, B, t, later):
    """Maximum forgone net gain under a fixed outside priority order."""
    inside = min(a, B)
    return inside + min(later, max(0, B - inside - t))


def exhaustive():
    """Enumerate *ordered* outside effects, schedules and caps for the rank rule."""
    nchecks = 0
    for m in range(7):
        for effects in product((-1, 0, 1), repeat=m):
            for t in range(m + 1):
                later = effects[t:].count(1)
                by_size = [
                    max(sum(p[t:]) for p in combinations(effects, j))
                    for j in range(m + 1)
                ]
                upto = list(accumulate(by_size, max))
                for a in range(4):
                    for B in range(m + a + 1):
                        direct = max(
                            i + upto[min(m, B - i)] for i in range(min(B, a) + 1)
                        )
                        assert ordered_loss(a, B, t, later) == direct
                        nchecks += 1
    print("Exact rank-rule comparisons", nchecks)


def persistent(n, test):
    for k in range(n, 0, -1):
        if not test(k):
            return k + 1
    return 1


def family(x, a, nout, positions, harms, c=1):
    """Uniform, predicted and optimal order for every subset of an eligible pool."""
    n = x.e + nout
    b = len(positions)
    assert 1 <= c <= x.s - a and a + b <= x.e and b + harms <= nout
    F = frontier(n, x.p, x.z, x.ell, a, b, harms, c)
    uniform = (F[x.e], query(F, lambda k: k))

    # For larger quotas all eligible outside calls survive.
    def ordered(ranks):
        def passed(k, B):
            if k < x.e:
                return quantile(x.p, x.z, x.ell, k) >= c + min(B, a + b)
            t = k - x.e
            later = sum(j > t for j in ranks)
            return x.s - ordered_loss(a, B, t, later) >= c

        return (
            persistent(n, lambda k: passed(k, x.e)),
            persistent(n, lambda k: passed(k, k)),
        )

    score = ordered(positions)
    # Check the rank criterion against the full cap-by-cap decision.
    h = x.s - a - c
    if 0 <= h < b:
        rho = positions[b - h - 1]
        assert score == (x.e + min(rho, x.e - a - h), x.e + rho)
    oracle = ordered(range(1, b + 1))
    assert all(v <= u for u, v in zip(uniform, oracle))
    assert all(v <= u for u, v in zip(score, oracle))
    return uniform, score, oracle


def prefix(x, seq, c, base):
    """Here the incumbent is the actual prefix, with no adversarial subset."""
    signed = [0]
    for _, w, z, l in seq[1:]:
        if w + z + l == len(signed):
            signed.append(w - l)

    def gain(k, B, rule):
        a, w, z, l = seq[B]
        visible = quantile(x.p, x.z, x.ell, min(k, x.e))
        t = min(max(k - x.e, 0), w + z + l)
        if rule == "uniform":
            kept = quantile(w, z, l, t)
        elif rule == "score":
            kept = signed[t]
        else:
            kept = min(t, w) - max(t - w - z, 0)
        return visible + kept - a - w + l

    return tuple(
        (
            persistent(x.N, lambda k, mode=mode: gain(k, base, mode) >= c),
            persistent(x.N, lambda k, mode=mode: gain(k, k, mode) >= c),
        )
        for mode in ("uniform", "score", "oracle")
    )


def chance(x, plan, k, c):
    """Exact probability by counting dropped wins and harms on a known plan."""
    a, w, z, l = plan
    assert k >= x.e
    d = max(w + z + l - (k - x.e), 0)
    good = sum(
        comb(w, i) * comb(l, j) * comb(z, d - i - j)
        for i in range(w + 1)
        for j in range(l + 1)
        if 0 <= d - i - j <= z and x.s - a - i + j >= c
    )
    return Fraction(good, comb(w + z + l, d))


def reserved(x, seq):
    assert (x.e, x.s, x.a, x.stop_hits) == (59, 12, 0, 614)
    assert (seq[145], seq[150]) == ((0, 5, 82, 4), (0, 5, 87, 4))
    assert {(a, w, l) for a, w, z, l in seq[145:185]} == {(0, 5, 4)}
    F = frontier(x.N, x.p, x.z, x.ell, x.a, x.b, x.loss_other, 0)
    assert query(F, lambda k: k) == 145
    c = x.L
    result = prefix(x, seq, c, 145)
    assert result == ((150, 184), (136, 136), (60, 61))
    print("Reserved Gemma, prefix", result)
    tex = []
    assert prefix(x, seq, c, 150)[0] == (155, 184)
    assert prefix(x, seq, c - 1, 145)[0] == (142, 106)
    for base, name, quota in [
        (145, "Frozen", 150),
        (150, "Extended", 155),
        (None, "Moving", 184),
    ]:
        values = {k: chance(x, seq[base or k], k, c) for k in range(x.e, x.N + 1)}
        assert max(k for k, v in values.items() if v < LEVEL) + 1 == quota
        if base is None:
            assert round(100 * float(values[155]), 2) == 80.51
            assert values[150] == Fraction(48743593, 61124064)
            assert values[183] == Fraction(208, 225) and values[184] == Fraction(
                121, 126
            )
        elif base == 150:
            assert values[150] == Fraction(48743593, 61124064)
            assert values[155] == 1
        else:
            assert values[150] == 1
        points = [
            f"({(k - 140) * 4.05:.3f},{(float(values[k]) * 100 - 60) * 2.7:.4f})"
            for k in range(140, 193)
        ]
        tex.append("\\def\\Prefix" + name + "{" + " --\n".join(points) + "}\n")
    return "".join(tex), result


def pair(quotas):
    return "$" + r"\to".join(map(str, quotas)) + "$"


def tables():
    groups = defaultdict(list)
    for r in read("counts"):
        groups[key(r)].append(Counts(*(int(r[k]) for k in Counts._fields)))
    totals = {k: sum_counts(v) for k, v in groups.items()}
    scopes = {
        (r["panel"], r["model"], r["width"]): r for r in read("scopes") if r["c"] == "1"
    }
    positions = defaultdict(list)
    for r in read("win_positions"):
        positions[r["panel"], r["model"]].append(int(r["outside_win_rank"]))
    seqs = histories((DATA / "prefix_counts.csv").read_text())
    main, selectors, rows, positive_rows = [], [], [], []
    counts = Counter()
    table_order = []
    for i, group in enumerate(GROUPS):
        seq = seqs[group]
        a = sum(v[0] > u[0] for u, v in pairwise(seq))
        _, w, z, l = seq[-1]
        ranks = positions[group]
        pos = [j for j in ranks if j <= w + z + l]
        assert len(pos) == w
        assert pos == [sum(v[1:]) for u, v in pairwise(seq) if v[1] > u[1]]
        held = group[0] == "reserved"
        widths = WIDTHS[:1] if held else WIDTHS
        if i == 4:
            selectors.append(r"\midrule")
        for idx, width in enumerate(widths):
            x = totals[group + (width,)]
            info = scopes[group + (width,)]
            assert x.b == len(ranks)
            full = family(x, x.a, x.N - x.e, ranks, x.loss_other)
            positive = family(x, a, w + z + l, pos, l)
            padded = seq + [seq[-1]] * (x.N + 1 - len(seq))
            known = prefix(x, padded, 1, x.e)

            def vals(*names, info=info):
                return tuple(int(info[n]) for n in names)

            assert full[0] == vals("all_fixed", "all_equal")
            assert known[0] == vals("known_fixed", "known_equal")
            bounded = vals("bounded_fixed", "bounded_growing_equal")
            primary = [full[0], bounded, positive[0], known[0]]
            for cat, rule in zip(
                ("all", "positive", "prefix"), (full, positive, known)
            ):
                rows.append([*group, width, cat, *[j for r in rule for j in r]])
            if held or width == "2x8":
                selectors.append(" & ".join([LABELS[i], *map(pair, primary)]) + r"\\")
                if i == 4:
                    positive_rows.append(r"\midrule")
                values = [
                    LABELS[i],
                    "$" + width.replace("x", r"{\times}") + "$",
                    x.e,
                    len(seq) - 1,
                    w + z + l,
                    a,
                    w,
                    l,
                    *map(pair, positive),
                ]
                positive_rows.append(" & ".join(map(str, values)) + r"\\")
            if i == 5:
                plot, _ = reserved(x, padded)
            if i == 1 and width == "1x4":
                for label, case in [
                    ("All", full),
                    ("Pool $P$", positive),
                    ("Prefix", known),
                ]:
                    best = min(case[0][1], case[1][1])
                    cells = [label]
                    for j, (fixed, equal) in enumerate(case):
                        right = f"{equal:,}".replace(",", "{,}")
                        if j < 2 and equal == best:
                            right = r"\mathbf{" + right + "}"
                        cells.append("$" + f"{fixed}\\to{right}$")
                    table_order.append(" & ".join(cells) + r"\\")
                # The equal-budget decision at K=200, conditional on P.
                assert (a, w, x.s, x.e) == (11, 9, 16, 70)
                m, t = 200 - a, 200 - x.e
                assert w <= m <= w + z
                h = x.s - a - 1
                good = sum(comb(w, j) * comb(m - w, t - j) for j in range(w - h, w + 1))
                assert round(100 * good / comb(m, t), 2) == 89.10
                assert x.s - ordered_loss(a, 200, t, sum(v > t for v in pos)) == 2
            if held:
                continue
            for k, (b0, eq) in enumerate(primary):
                counts[k] += eq > b0
            assert max(known[0]) < x.e
            assert int(info["bounded_fixed"]) == int(info["bounded_static_equal"])
            assert (x.L - x.b < 1) == (full[0][0] > x.e) == (full[0][1] > full[0][0])
            cap0 = frontier(x.N, x.p, x.z, x.ell, x.a, x.b, x.loss_other, 0)
            no_loss = cap0[x.e], query(cap0, lambda k: k)
            counts["zero"] += no_loss[1] > no_loss[0]
            if not idx:
                n_str = f"{x.N:,}".replace(",", "{,}")
                main.append(
                    f"\\rowcolor{{grpBg}}\\multicolumn{{13}}{{@{{}}l@{{}}}}"
                    f"{{\\textbf{{{LABELS[i]}}} "
                    f"($N={n_str}$, $e={x.e}$, $a={x.a}$, $b={x.b}$, $w={x.loss_other}$)}}\\\\"
                )

            def amp_str(pair):
                fx, eq = pair
                val = eq / fx
                ratio = f"{val:.2f}"
                if val >= 3.0:
                    return f"\\cellcolor{{ampHi}}\\textbf{{{ratio}$\\times$}}"
                if val >= 1.5:
                    return f"\\cellcolor{{ampMd}}\\textbf{{{ratio}$\\times$}}"
                if eq > fx:
                    return f"\\cellcolor{{ampLo}}\\textbf{{{ratio}$\\times$}}"
                return f"{ratio}$\\times$"

            def ret_pct(c_val):
                g = max(0, x.a + x.b + c_val - x.s)
                return f"{round(100 * g / x.b)}\\%"

            cells = [
                "$" + width.replace("x", r"{\times}") + "$",
                f"{x.p}/{x.ell}",
                x.s,
                x.L - x.b,
                x.L,
                ret_pct(0),
                *no_loss,
                amp_str(no_loss),
                ret_pct(1),
                *full[0],
                amp_str(full[0]),
            ]
            main.append(
                " & ".join(
                    f"${v}$" if isinstance(v, int) and v < 0 else str(v) for v in cells
                )
                + r"\\"
            )
    assert counts["zero"] == 6
    assert [counts[j] for j in range(4)] == [7, 6, 2, 0]
    print("Strict increases, discovery", [counts[j] for j in range(4)])
    fields = ["panel", "model", "width", "family"]
    fields += [
        f"{rule}_{cap}"
        for rule in ("uniform", "score", "oracle")
        for cap in ("fixed", "equal")
    ]
    return {
        "tables/order.tex": "\n".join(table_order) + "\n",
        "tables/maincaps.tex": "\n".join(main) + "\n",
        "tables/selector.tex": "\n".join(selectors) + "\n",
        "supplement/data/positive.tex": "\n".join(positive_rows) + "\n",
        "supplement/data/order.csv": output_csv(fields, rows),
        "figures/retention-points.tex": plot,
    }


def main():
    if not __debug__:
        raise SystemExit("Run with assertions enabled.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--export", type=Path)
    parser.add_argument("--exhaustive", action="store_true")
    args = parser.parse_args()
    if args.exhaustive:
        exhaustive()
    if args.source:
        for name, contents in archive(args.source).items():
            if args.export:
                dest = args.export / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_text(contents)
            else:
                assert (ROOT / name).read_text() == contents, name
    cost_bounds()
    equal_capacity_example()
    for name, contents in tables().items():
        if args.export:
            dest = args.export / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(contents)
        else:
            assert (ROOT / name).read_text() == contents, name
            print("Checked", name)


if __name__ == "__main__":
    main()
