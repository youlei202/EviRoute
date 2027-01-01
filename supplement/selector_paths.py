"""Reproduce the selector comparisons in Sections 6.3--6.5 and supplement M.

Use the supplied ranked effects, or pass --source PATH to check them against
EviRoute at 1ebe129. --export DIR writes a separate copy of the input and
output tables below DIR. The full target sweeps hold all predictions fixed.
"""

import argparse
import csv
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from io import StringIO
from itertools import pairwise
from pathlib import Path

from audit_frontier import quantile
from check import Counts, distribution, key, read, threshold
from queue_audit import GROUPS, histories, output_csv
from replay_budgets import WIDTHS, diagonal, front, sum_counts
from retention import chance

DATA = Path(__file__).parent / "data"
ORDER = "selector_orders.csv"
ALTERNATES = "outside_order.csv"
SELECTORS = ("length", "distance", "forest")
EFFECT = {-1: "l", 0: "n", 1: "w"}


def ordered(raw, method):
    return sorted(raw, key=lambda v: (-v[method], v["idx"]))


def extract(source):
    sys.path.insert(0, str(source.resolve()))
    from studies.repair_e16 import frontier as fr

    predictions = {
        tuple(v[:4]): v[4] for v in fr.ev.records(fr.HERE / "data/masked.jsonl.gz")
    }
    features = {
        tuple(v[:4]): v[4:] for v in fr.ev.records(fr.ev.DATA / "features.jsonl.gz")
    }
    orders = []
    alternate = []
    for group in GROUPS:
        raw = fr.histories(*group, predictions)
        for v in raw:
            x = features[group + (v["db"], v["idx"])]
            v["length"] = x[3] + x[4]
            v["distance"] = Fraction(x[5], max(1, x[6]))
        pool = ordered((r for r in raw if r["score"] > 0), "score")
        for method in SELECTORS[:2]:
            effects = "".join(
                EFFECT[v["d"]].upper() if v["E"] else EFFECT[v["d"]]
                for v in ordered(raw, method)
            )
            orders.append((*group, method, effects))
        if group == ("bird", "32B"):
            # Compare the same 97 visible calls with two distinct old queues.
            for old, expected in (
                (pool[:97], (24, 1)),
                ([v for v in raw if v["d"] == 1], (20, 27)),
            ):
                ids = {v["idx"] for v in old}
                changes = Counter()
                for v in raw:
                    baseline = v["M"] if v["idx"] in ids else v["I"]
                    visible = v["caps"]["2x8"][1] if v["E"] else v["I"]
                    changes[visible - baseline] += 1
                assert (changes[1], changes[-1]) == expected
        if group == ("reserved", "Gemma31B"):
            outside = [v for v in pool if not v["E"]]
            ranks = {
                m: {v["idx"]: j for j, v in enumerate(ordered(outside, m), 1)}
                for m in SELECTORS[:2]
            }
            alternate = [
                (j, v["d"], ranks["length"][v["idx"]], ranks["distance"][v["idx"]])
                for j, v in enumerate(outside, 1)
            ]
    assert not predictions
    return {
        ORDER: output_csv(["panel", "model", "selector", "effects"], orders),
        ALTERNATES: output_csv(["forest", "gain", "length", "distance"], alternate),
    }


def decode(s):
    seq = [(0, 0, 0, 0)]
    a = w = z = l = 0
    for ch in s:
        assert ch in "WLNwln"
        a += (ch == "W") - (ch == "L")
        w += ch == "w"
        l += ch == "l"
        z += ch == "n"
        seq.append((a, w, z, l))
    return seq


def path(x, seq, base=None, order=None):
    """Lower 95 percent gain floors at every quota. None means B=K."""
    gains = []
    for k in range(1, x.N + 1):
        a, w, z, l = seq[base or k]
        visible = quantile(x.p, x.z, x.ell, min(k, x.e))
        take = min(max(0, k - x.e), w + z + l)
        if order is None:
            retained = quantile(w, z, l, take)
        else:
            # First restrict to the scheduled outside prefix, then rerank.
            ranked = sorted(order[: w + z + l])
            retained = sum(v for _, v in ranked[:take])
        gains.append(visible + retained - a - w + l)
    return gains


def first(gains, c):
    return next((k for k, g in enumerate(gains, 1) if g >= c), None)


def crossed(x, seq, orders):
    results = []
    for method in SELECTORS:
        order = [(int(r[method]), int(r["gain"])) for r in orders]
        assert sorted(k for k, _ in order) == list(range(1, 1 + len(order)))
        assert [v for _, v in order] == [
            r[1] - q[1] - r[3] + q[3]
            for q, r in pairwise(seq)
            if sum(r[1:]) > sum(q[1:])
        ]
        results.append(
            tuple(threshold(path(x, seq, B, order), 12) for B in (145, None))
        )
    assert results == [(147, 179), (149, 184), (136, 136)]
    print("Gemma, fixed/growing queue with length, distance, forest retention", results)


def checks(grouped):
    reduced = grouped["bird", "32B", "2x8"]
    gaps = []
    for j in range(len(reduced)):
        x = sum_counts(reduced[:j] + reduced[j + 1 :])
        F = front(x, 1)
        gaps.append(diagonal(F) - F[97])
    assert (len(gaps), min(gaps), max(gaps)) == (54, 12, 68)
    x = sum_counts(grouped["spider", "32B", "2x8"])
    for c, expected in [(16, (200, 443)), (17, (205, 560)), (18, (210, 748))]:
        F = front(x, c)
        assert (F[121], diagonal(F)) == expected
    print("54 database deletions, excess at B=97", min(gaps), max(gaps))
    x = sum_counts(grouped["bird", "32B", "2x8"])
    F = front(x, 1)
    assert (F[x.a + 123], F[x.a + 124]) == (150, 151)


def tabulate(finite, reserved):
    """Table S14 and representative endpoints from the complete sweeps."""
    totals = defaultdict(list)
    for panel, model, width, _, name, _, eq in finite:
        if width == ("6x24" if panel == "reserved" else "2x8"):
            totals[panel, model].append(eq)
    assert list(totals) == GROUPS
    labels = [
        "BIRD Qwen",
        "BIRD Gemma",
        "Spider Qwen",
        "Spider Gemma",
        "Reserved Qwen",
        "Reserved Gemma",
    ]
    listing = []
    for group, label in zip(GROUPS, labels, strict=True):
        if group == ("reserved", "32B"):
            listing.append(r"\midrule")
        probe = r"$6{\times}24$" if group[0] == "reserved" else r"$2{\times}8$"
        listing.append(" & ".join([label, probe, *map(str, totals[group])]) + r"\\")
    paths = {(m, b, c): (f, k) for m, _, b, c, _, f, _, k in reserved}
    ends = []
    for model, label, anchors, last in [
        ("32B", "Qwen", (110, 90), 27),
        ("Gemma31B", "Gemma", (59, 145), 12),
    ]:
        if model == "Gemma31B":
            ends.append(r"\midrule")
        for c in (1, last - 2, last - 1, last):
            row = [label if c == 1 else "", str(c)]
            for base in anchors:
                fixed, equal = paths[model, base, c]
                row.append("$" + str(fixed) + r"\to" + str(equal) + "$")
            ends.append(" & ".join(row) + r"\\")
    return {
        "finite.tex": "\n".join(listing) + "\n",
        "endpoints.tex": "\n".join(ends) + "\n",
    }


def calculate(inputs):
    grouped = defaultdict(list)
    for r in read("counts"):
        grouped[key(r)].append(Counts(*(int(r[k]) for k in Counts._fields)))
    checks(grouped)
    seqs = histories((DATA / "prefix_counts.csv").read_text())
    other = {
        (r["panel"], r["model"], r["selector"]): decode(r["effects"])
        for r in csv.DictReader(StringIO(inputs[ORDER]))
    }
    alternate = list(csv.DictReader(StringIO(inputs[ALTERNATES])))
    finite = []
    discovery = []
    reserved = []
    contrasts = Counter()
    first_diff = 0
    for group in GROUPS:
        held = group[0] == "reserved"
        for width in WIDTHS[:1] if held else WIDTHS:
            batch = group + (width,)
            x = sum_counts(grouped[batch])
            learned = seqs[group]
            learned = learned + [learned[-1]] * (x.N + 1 - len(learned))
            seq_list = [other[group + (m,)] for m in SELECTORS[:2]] + [learned]
            fixed = []
            equal = []
            for seq in seq_list:
                assert len(seq) == x.N + 1
                fixed.append(path(x, seq, x.e))
                equal.append(path(x, seq))
            pairs = [(threshold(a, 1), threshold(b, 1)) for a, b in zip(fixed, equal)]
            joint = tuple(
                threshold(list(map(min, zip(*values))), 1) for values in (fixed, equal)
            )
            assert joint == tuple(map(max, zip(*pairs)))
            F = front(x, 1)
            for name, (u, v) in zip(
                (*SELECTORS, "all_three", "any_queue"),
                pairs + [joint, (F[x.e], diagonal(F))],
            ):
                finite.append([*batch, x.e, name, u, v])
            A, M = fixed[-1], equal[-1]
            if held:
                if group[1] == "Gemma31B":
                    crossed(x, learned, alternate)
                for B in (x.e, diagonal(front(x, 0)), 150):
                    frozen = path(x, learned, B)
                    for c in range(1, x.L + 1):
                        reserved.append(
                            [
                                group[1],
                                width,
                                B,
                                c,
                                first(frozen, c),
                                threshold(frozen, c),
                                first(M, c),
                                threshold(M, c),
                            ]
                        )
                continue
            for c in range(1, x.L + 1):
                F = front(x, c)
                fixedK, equalK = threshold(A, c), threshold(M, c)
                discovery.append(
                    [
                        *batch,
                        c,
                        x.s - c,
                        F[x.e],
                        diagonal(F),
                        first(A, c),
                        fixedK,
                        first(M, c),
                        equalK,
                    ]
                )
                contrasts["all"] += diagonal(F) > F[x.e]
                contrasts["prefix"] += equalK > fixedK
                first_diff += int(first(A, c) != fixedK or first(M, c) != equalK)
                if equalK > fixedK:
                    assert (
                        group == ("bird", "32B")
                        and c == x.L
                        and x.s - c == 5
                        and equalK == 711
                    )
            if batch == ("bird", "32B", "6x24"):
                assert (first(M, 34), threshold(M, 34)) == (89, 711)
                _, mass, n = distribution(x.p, x.z, x.ell, 89)
                assert (
                    round(100 * sum(v for k, v in mass.items() if k >= 34) / n, 4)
                    == 95.6084
                )
                assert [
                    round(100 * float(chance(x, learned[k], k, 34)), 4)
                    for k in (560, 710, 711)
                ] == [87.9522, 94.9864, 95.2861]
            if batch == ("spider", "32B", "2x8"):
                assert [
                    x.stop_hits + learned[k][0] + learned[k][1] - learned[k][3]
                    for k in (125, 13)
                ] == [1048, 1031]
    assert (len(discovery), len(reserved), len(finite), first_diff) == (
        332,
        117,
        90,
        42,
    )
    assert contrasts == {"all": 210, "prefix": 4}
    columns = ["panel", "model", "probe"]
    endpoints = [
        "prefix_fixed_first",
        "prefix_fixed_persistent",
        "prefix_equal_first",
        "prefix_equal_persistent",
    ]
    return {
        **tabulate(finite, reserved),
        "selectors.csv": output_csv(
            columns + ["fixed_cap", "selector", "fixed", "equal"], finite
        ),
        "discovery.csv": output_csv(
            columns + ["c", "s_minus_c", "all_fixed", "all_equal"] + endpoints,
            discovery,
        ),
        "reserved.csv": output_csv(
            ["model", "probe", "anchor_B", "c"] + endpoints, reserved
        ),
    }


def main():
    if not __debug__:
        raise SystemExit("Enable assertions.")
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", type=Path)
    p.add_argument("--export", type=Path)
    args = p.parse_args()
    inputs = (
        extract(args.source)
        if args.source
        else {name: (DATA / name).read_text() for name in (ORDER, ALTERNATES)}
    )
    for name, value in {**inputs, **calculate(inputs)}.items():
        if args.export:
            args.export.mkdir(parents=True, exist_ok=True)
            (args.export / name).write_text(value)
        else:
            assert (DATA / name).read_text() == value, name
            print("Checked", name)


if __name__ == "__main__":
    main()
