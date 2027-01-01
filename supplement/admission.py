"""Recompute the admission decisions from anonymous ranks and signed gains.

Python 3.12 standard library. Run with no arguments to check the packaged
results. With --source PATH reconstruct all ranks from EviRoute at 1ebe129.
Use --export DIR to write the generated files in a separate directory.
"""

import argparse
import csv
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from io import StringIO
from pathlib import Path

from check import Counts, distribution, key, read, threshold
from queue_audit import GROUPS, histories, output_csv
from replay_budgets import WIDTHS, diagonal, front, sum_counts
from retention import LEVEL, chance
from selector_paths import EFFECT, decode, ordered, path

DATA = Path(__file__).parent / "data"
NAMES = ("forest", "length", "distance")
MASKS = ("F", "L", "FL", "D", "FD", "LD", "FLD")


def extract(source):
    sys.path.insert(0, str(source.resolve()))
    from studies.repair_e16 import frontier as fr

    pred = {tuple(r[:4]): r[4] for r in fr.ev.records(fr.HERE / "data/masked.jsonl.gz")}
    feats = {
        tuple(r[:4]): r[4:] for r in fr.ev.records(fr.ev.DATA / "features.jsonl.gz")
    }
    rows = []
    for group in GROUPS:
        raw = fr.histories(*group, pred)
        for v in raw:
            x = feats[group + (v["db"], v["idx"])]
            v["length"] = x[3] + x[4]
            v["distance"] = Fraction(x[5], max(1, x[6]))
        forest = ordered((v for v in raw if v["score"] > 0), "score")
        lists = [forest, ordered(raw, "length"), ordered(raw, "distance")]
        ranks = [{v["idx"]: j for j, v in enumerate(seq, 1)} for seq in lists]
        for v in lists[1]:
            change = EFFECT[v["d"]]
            rows.append(
                [
                    *group,
                    *(r.get(v["idx"], 0) for r in ranks),
                    change.upper() if v["E"] else change,
                ]
            )
    assert not pred
    return output_csv(["panel", "model", *NAMES, "effect"], rows)


def parse(contents):
    groups = defaultdict(list)
    for row in csv.DictReader(StringIO(contents)):
        ranks = tuple(int(row[n]) for n in NAMES)
        groups[row["panel"], row["model"]].append((ranks, row["effect"]))
    assert list(groups) == GROUPS
    return groups


def prefix_stats(rows, mask):
    """Union of the top k entries of the selected lists, for every k."""
    additions = [Counter() for _ in range(len(rows) + 1)]
    for ranks, effect in rows:
        enter = min(
            (r for i, r in enumerate(ranks) if r and mask & (1 << i)), default=0
        )
        if enter:
            additions[enter][effect] += 1
    total = Counter()
    result = []
    for step in additions:
        total.update(step)
        n = total["w"] + total["n"] + total["l"]
        result.append((total.total(), total["W"], total["w"], n, total["l"]))
    return result


def prefixes(group, rows):
    """Check all ranks against the existing three prefix traces."""
    seqs = []
    for i, name in enumerate(NAMES):
        ranking = sorted((r[i], v) for r, v in rows if r[i])
        assert [k for k, _ in ranking] == list(range(1, 1 + len(ranking)))
        effects = "".join(v for _, v in ranking)
        seq = decode(effects)
        if name == "forest":
            assert seq == histories((DATA / "prefix_counts.csv").read_text())[group]
        else:
            assert len(ranking) == len(rows)
            assert effects == next(
                r["effects"]
                for r in read("selector_orders")
                if (r["panel"], r["model"], r["selector"]) == group + (name,)
            )
        seqs.append(seq + [seq[-1]] * (len(rows) + 1 - len(seq)))
    return seqs


def early(x, k, goal):
    _, mass, n = distribution(x.p, x.z, x.ell, k)
    return Fraction(sum(v for j, v in mass.items() if j >= goal), n)


def pool_success(x, pool, k, c):
    """Minimum probability for any subset of the pool of size at most k."""
    _, a, b, n, w = pool
    if k <= x.e:
        return early(x, k, c + min(k, a + b))
    h = min(k - a, n)
    if x.s - a - b >= c:
        return Fraction(1)

    # Among nonnegative prefixes the longest is worst. Check each longer
    # prefix separately, including those with negative effects.
    def test(m):
        wins, losses = min(b, m), max(m - n + w, 0)
        return chance(x, (a, wins, m - wins - losses, losses), k, c)

    return min(test(m) for m in range(min(n - w, h), h + 1))


def count_success(x, k, c, d):
    assert k >= x.e and k <= x.N - x.e - x.loss_other
    m = min(d, k - x.a)
    return chance(x, (x.a, min(x.b, m), max(0, m - x.b), 0), k, c)


def pct(v):
    return f"{100 * float(v):.6f}"


def brief(v):
    return round(100 * float(v), 4)


def exercise(x, seqs, pools, batch, k, c):
    f = front(x, c)
    d = max(i for i in range(k + 1) if f[min(k, x.a + i)] <= k)
    cap, limited = (count_success(x, k, c, i) for i in (k, d))
    assert limited >= LEVEL and ((cap >= LEVEL) == (d == k))
    nxt = count_success(x, k, c, d + 1) if d < k else None
    assert nxt is None or nxt < LEVEL
    outside = [sum(seq[k][1:]) for seq in seqs]
    exact = [chance(x, seq[k], k, c) for seq in seqs]
    assert min(exact) >= LEVEL
    if batch[0] != "reserved" or k == 150:
        assert min(exact) == 1
    probs = [pool_success(x, pool[k], k, c) for pool in pools]
    for i, p in enumerate(probs, 1):
        assert cap <= p
        assert all(p <= q for j, q in enumerate(probs, 1) if j & i == j)
    lost = sum(i > d for i in outside)
    if batch == ("bird", "32B", "2x8") and k == 150:
        assert pools[-1][k][:3] == (424, 3, 8)
        assert outside == [133, 135, 133]
        assert (d, brief(limited), brief(nxt), f[k], diagonal(f)) == [
            (136, 95.0382, 94.6858, 154, 157),
            (123, 95.239, 94.8153, 160, 168),
        ][c]
    if batch == ("bird", "Gemma31B", "1x4") and k == 200:
        assert pools[-1][k][:3] == (520, 11, 11)
        assert [brief(q) for q in probs] == [
            [100, 100, 97.2411, 100, 99.8546, 100, 91.3635],
            [100, 100, 89.1042, 100, 98.6974, 100, 76.7792],
        ][c]
    return [
        *batch,
        k,
        c,
        f[x.e],
        diagonal(f),
        f[k],
        pct(cap),
        d,
        pct(limited),
        pct(nxt) if nxt is not None else "",
        *outside,
        lost,
        *map(pct, exact),
        *pools[-1][k],
        *map(pct, probs),
    ], (cap, lost, probs[-1])


def trajectories(x, seqs, pools, batch, c):
    outcomes = [path(x, s) for s in seqs]
    forest = threshold(outcomes[0], c)
    joint = threshold(list(map(min, zip(*outcomes))), c)
    any_k = diagonal(front(x, c))
    assert 1 <= forest <= joint <= any_k <= x.N
    missed = []
    failing = []
    # Once all queues pass persistently, every subfamily passes too.
    for k in range(1, any_k):
        score = pool_success(x, pools[-1][k], k, c)
        if score < LEVEL:
            failing.append(k)
        if k >= forest and min(v[k - 1] for v in outcomes) < c:
            assert score < LEVEL
            assert k < x.e
            missed.append(k)
    persistent = max(failing, default=0) + 1
    assert joint <= persistent <= any_k
    if batch == ("spider", "32B", "1x4") and c == 0:
        assert missed == [15, 16, 17]

        def point(seq):
            a, w, _, l = seq[15]
            return brief(early(x, 15, a + w - l))

        assert [round(point(s), 2) for s in seqs[:2]] == [97.78, 91.92]
    if batch == ("bird", "Gemma31B", "1x4"):
        assert persistent == (381, 598)[c]
    return [*batch, c, forest, joint, persistent, any_k, " ".join(map(str, missed))]


def calculate(contents):
    totals = defaultdict(list)
    for r in read("counts"):
        totals[key(r)].append(Counts(*(int(r[q]) for q in Counts._fields)))
    admissions, paths, stats = [], [], defaultdict(list)
    for group, rows in parse(contents).items():
        seqs = prefixes(group, rows)
        pools = [prefix_stats(rows, m) for m in range(1, 8)]
        held = group[0] == "reserved"
        for width in WIDTHS[:1] if held else WIDTHS:
            batch = group + (width,)
            x = sum_counts(totals[batch])
            assert pools[-1][-1] == (x.N, x.a, x.b, x.N - x.e, x.loss_other)
            for c in (0, 1):
                paths.append(trajectories(x, seqs, pools, batch, c))
                for k in (150, 200):
                    row, values = exercise(x, seqs, pools, batch, k, c)
                    admissions.append(row)
                    if not held:
                        stats[k, c].append(values)
    for (k, c), cases in sorted(stats.items()):
        passed = sum(t[0] >= LEVEL for t in cases)
        excluded = sum(t[1] for t in cases)
        pools_ok = sum(t[2] >= LEVEL for t in cases)
        low = min(t[2] for t in cases)
        if k == 150:
            assert (passed, excluded, pools_ok, brief(low)) == [
                (11, 9, 16, 99.4593),
                (11, 13, 16, 96.512),
            ][c]
        print(
            k,
            c,
            "cap only",
            passed,
            "excluded",
            excluded,
            "pool",
            pools_ok,
            "minimum",
            pct(low),
        )
    for c in (0, 1):
        discovery = [r for r in paths if r[0] != "reserved" and r[3] == c]
        assert sum(bool(r[-1]) for r in discovery) == [1, 3][c]
        print("c", c, "selector changes", [(r[:3], r[-1]) for r in discovery if r[-1]])
    base = ["panel", "model", "probe"]
    return {
        "admissions.csv": output_csv(
            base
            + [
                "K",
                "c",
                "fixed_e",
                "equal",
                "fixed_K",
                "cap_pct",
                "d",
                "limited_pct",
                "next_pct",
                *(n + "_nonempty" for n in NAMES),
                "excluded",
                *(n + "_replay_pct" for n in NAMES),
                "size",
                "a",
                "b",
                "outside",
                "losses",
                *(v + "_pct" for v in MASKS),
            ],
            admissions,
        ),
        "pool_paths.csv": output_csv(
            base + ["c", "forest", "named", "pooled", "unrestricted", "missed_at"],
            paths,
        ),
    }


def tabulate(files):
    """Build both admission tables from the numeric results."""
    rows = list(csv.DictReader(StringIO(files["admissions.csv"])))
    rows = {
        (r["panel"], r["model"], r["probe"], int(r["K"]), int(r["c"])): r for r in rows
    }
    tracks = list(csv.DictReader(StringIO(files["pool_paths.csv"])))
    tr = {(r["panel"], r["model"], r["probe"], int(r["c"])): r for r in tracks}
    results = []
    labels = [
        "BIRD Qwen",
        "BIRD Gemma",
        "Spider Qwen",
        "Spider Gemma",
        "Reserved Qwen",
        "Reserved Gemma",
    ]
    for i, group in enumerate(GROUPS):
        if i and i < 5:
            results.append(r"\midrule")
        for idx, w in enumerate(WIDTHS if i < 4 else WIDTHS[:1]):
            batch = group + (w,)
            row = [
                labels[i] if idx == 0 else "",
                "$" + w.replace("x", r"{\times}") + "$",
            ]
            for c in (0, 1):
                r = rows[batch + (150, c)]
                t = tr[batch + (c,)]
                if c == 0:
                    row.append(r["size"])
                row.extend([r["d"], r["excluded"], t["named"], t["pooled"]])
            results.append(" & ".join(row) + r"\\")
    files["mixing.tex"] = "\n".join(results) + "\n"

    def cell(prob):
        val = float(prob)
        label = ("100" if val == 100 else f"{val:.2f}") + r"\%"
        return r"\textbf{" + label + "}" if val >= 95 else label

    def line(label, values):
        return " & ".join([label, *map(cell, values)]) + r"\\"

    a = ("bird", "32B", "2x8")
    q = [rows[a + (150, c)] for c in (0, 1)]
    x = sum_counts(
        [
            Counts(*(int(r[field]) for field in Counts._fields))
            for r in read("counts")
            if key(r) == a
        ]
    )
    first = [line("Cap only", [v["cap_pct"] for v in q])]
    for d in (136, 123):
        first.append(
            line(
                f"At most {d} nonempty",
                [pct(count_success(x, 150, c, d)) for c in (0, 1)],
            )
        )
    first.append(line("All three lists pooled", [v["FLD_pct"] for v in q]))
    g = [rows[("bird", "Gemma31B", "1x4", 200, c)] for c in (0, 1)]
    second = []
    for label, fields in [
        ("Replay each list", [n + "_replay_pct" for n in NAMES]),
        ("All three lists pooled", ["FLD_pct"]),
        ("Any pair of lists", ["FL_pct", "LD_pct", "FD_pct"]),
        ("Forest alone or Length with Distance", ["F_pct", "LD_pct"]),
    ]:
        second.append(line(label, [min(float(r[f]) for f in fields) for r in g]))
    for name, tab in (("admitq", first), ("admitg", second)):
        files[name + ".tex"] = "\n".join(tab) + "\n"
    return files


def compare_caps(contents):
    """Keep the same 520 eligible requests when varying the two capacities."""
    group = ("bird", "Gemma31B")
    ranked = parse(contents)[group]
    pools = prefix_stats(ranked, 7)
    size, a, b, n, w = pools[200]
    assert (size, a, b, n, w) == (520, 11, 11, 453, 15)
    x = sum_counts(
        [
            Counts(*(int(r[field]) for field in Counts._fields))
            for r in read("counts")
            if key(r) == group + ("1x4",)
        ]
    )
    y = x._replace(N=x.e + n, a=a, b=b, loss_other=w)
    curves = []
    rows = []
    for c, lab, high, low in [(0, "Preserve", 250, 90), (1, "Gain", 320, 75)]:
        f = front(y, c)
        fixed, equal = f[200], diagonal(f)
        assert (fixed, equal) == [(207, 225), (221, 302)][c]
        traces = [[], []]
        for k in range(200, high + 1):
            values = []
            for j, B in enumerate((200, k)):
                # Every tested prefix ends before any negative effect.
                assert b <= B - a <= n - w
                prob = chance(x, (a, b, B - a - b, 0), k, c)
                # Cross-check using the sum of retained gains.
                take = min(k - x.e, B - a)
                _, mass, total = distribution(b, B - a - b, 0, take)
                good = sum(v for z, v in mass.items() if z + x.s - a - b >= c)
                assert prob == Fraction(good, total)
                assert (prob >= LEVEL) == (k >= (fixed, equal)[j])
                u = 200 * (k - 200) / (high - 200)
                v = 100 * (100 * float(prob) - low) / (100 - low)
                traces[j].append(f"({u:.4f},{v:.4f})")
                values.append(pct(prob))
            rows.append([c, k, *values])
        for policy, pts in zip(("Held", "Shared"), traces):
            curves.append(r"\def\Pool" + lab + policy + "{" + "--\n".join(pts) + "}")
        print(
            lab, "fixed-cap and equal-budget thresholds on frozen union", fixed, equal
        )
    return {
        "frozen.csv": output_csv(["c", "K", "fixed_pct", "equal_pct"], rows),
        "frozen.tex": "\n".join(curves) + "\n",
    }


def main():
    if not __debug__:
        raise SystemExit("Enable assertions.")
    p = argparse.ArgumentParser()
    p.add_argument("--source", type=Path)
    p.add_argument("--export", type=Path)
    args = p.parse_args()
    file = "pool_ranks.csv"
    ranks = extract(args.source) if args.source else (DATA / file).read_text()
    for name, value in {
        file: ranks,
        **tabulate(calculate(ranks)),
        **compare_caps(ranks),
    }.items():
        if args.export:
            args.export.mkdir(parents=True, exist_ok=True)
            (args.export / name).write_text(value)
        else:
            assert (DATA / name).read_text() == value, name
            print("Checked", name)


if __name__ == "__main__":
    main()
