"""Reproduce the revision tables without network, inference, SQL or training.

Run with Python 3.12. Row counts refer to model-request histories throughout.
"""

from collections import Counter, defaultdict
from fractions import Fraction
from itertools import product
from pathlib import Path
from statistics import median
import csv
import gzip
import json
import random
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from theory import transfer as tr
from theory.risk import Risk, joint_quota

DATA = HERE / "data"
PANELS = ("bird", "spider", "reserved")
CAPS = ["1x4", "2x8", "4x12", "6x24"]


def records(path):
    with gzip.open(path, "rt") as f:
        yield from map(json.loads, f)


def pct(ordered, p):
    x = p * (len(ordered) - 1)
    i = int(x)
    return ordered[i] + (x - i) * (ordered[min(i + 1, len(ordered) - 1)] - ordered[i])


def interval(rows, func, alpha=0.05):
    # Fixed allocation weights, resample databases. Descriptive only.
    counts = Counter(r["db"] for r in rows)
    values = Counter()
    for r in rows:
        values[r["db"]] += float(func(r))
    dbs = sorted(counts)
    randomizer = random.Random(tr.SEED)
    values0 = []
    for _ in range(tr.DRAWS):
        sample = randomizer.choices(dbs, k=len(dbs))
        values0.append(
            100 * sum(map(values.__getitem__, sample)) / sum(map(counts.__getitem__, sample))
        )
    values0.sort()
    return [round(pct(values0, f), 4) for f in (alpha / 2, 1 - alpha / 2)]


def select(scores, k):
    """Marginal inclusion probabilities of a top-K choice with uniform ties."""
    if k == 0:
        return [Fraction(0)] * len(scores)
    cutoff = sorted(scores, reverse=True)[k - 1]
    weight = Fraction(k - sum(v > cutoff for v in scores), scores.count(cutoff))
    out = [weight if v == cutoff else Fraction(int(v > cutoff)) for v in scores]
    assert sum(out) == k
    return out


def rows_for(panel, model, features, scores, times, stats):
    if panel == "reserved":
        data = list(records(DATA / f"reserved_{model}.jsonl.gz"))
    else:
        data = tr.load(panel, model)
    checks = {}
    if panel == "reserved":
        for i, v, cost, tok, failed, counts in records(DATA / f"checks_{model}.jsonl.gz"):
            assert i not in checks and v in (0, 1) and 3 <= cost <= 4 and tok > 0
            checks[i] = (v, cost, tok)
    paired = both = eligible = 0
    rows = []
    for r in data:
        pool = r["pool"]
        if len(pool) < 2:
            continue
        paired += 1
        if None in [pool[0][0], pool[1][0]]:
            continue
        both += 1
        if pool[0][:2] != pool[1][:2]:
            continue
        eligible += 1
        idx = (panel, model, r["db"], r["id"])
        x = features[idx]
        assert x[:3] == [int(pool[0][2] == 0), pool[0][2], pool[0][1]]
        if panel == "reserved":
            actions = r["answers"]
            change = r["d"]
        else:
            actions = r["pair"]["answers"]
            change = int(r["pair"]["kind"] == "set")
        y = r["reference"]
        assert all(actions[j][0] and 2 <= actions[j][1] <= 4 for j in "IMQC")
        assert actions["I"][0] == pool[0][0] and actions["I"][1] == 2
        acts = {j: actions[j][:] for j in "IMQC"}
        acts["F"] = acts["Q" if change else "C"]
        scores0 = {j: int(a[0] == y) for j, a in acts.items()}
        # Discovery has joint on every pair. Replication adds this call only on E.
        if x[0] or panel != "reserved":
            if panel == "reserved":
                hit, sql, tokens = checks.pop(r["id"])
            else:
                answer, sql, tokens = actions["joint"]
                hit = int(answer == y)
            assert sql <= 4
            scores0["joint"] = hit
            acts["joint"] = [None, sql, tokens]
        else:
            scores0["joint"] = scores0["I"]
            acts["joint"] = acts["I"]
        logged = times[panel, model, r["id"]]
        assert int(logged["empty"]) == x[0]
        rows.append(
            dict(
                db=r["db"],
                idx=r["id"],
                E=x[0],
                D=change,
                actions=acts,
                valid=int(y is not None),
                legit=int(y is not None and r["reference_rows"] == 0),
                forest=scores[idx],
                length=x[3] + x[4],
                distance=Fraction(x[5], max(1, x[6])),
                uniform=1,
                probe_rows=int(logged["rows"]),
                ticks=int(logged["ticks"]),
                ns=median([int(logged[f"ns{t}"]) for t in (1, 2, 3)]),
                **scores0,
            )
        )
    assert eligible == len(rows) and not checks
    stats["screen"].append(
        [
            panel,
            model,
            len(data),
            paired,
            both,
            eligible,
            len(set(r["db"] for r in rows)),
            sum(r["E"] for r in rows),
            sum(1 - r["valid"] for r in rows),
            sum(r["legit"] * r["E"] for r in rows),
        ]
    )
    return rows


def budget(rows):
    e = sum(z["E"] for z in rows)
    a = sum(z["M"] > z["I"] for z in rows if z["E"])
    b = sum(z["M"] > z["I"] for z in rows if not z["E"])
    harm = sum(z["M"] < z["I"] for z in rows if not z["E"])
    s = sum(z["Q"] - z["I"] for z in rows if z["E"])
    return tr.Budget(len(rows), e, s, a, b, harm)


def bounds(rows, all_draft=False):
    for r in rows:
        r["L"] = r["E"] * (r["Q"] - max(r["M"], r["I"]))
        r["U"] = int(r["C"] > r["Q"] and (r["D"] or all_draft))
        if not all_draft:
            assert r["U"] == max(0, r["C"] - r["F"])
    return [sum(r[j] for r in rows) for j in ("D", "L", "U")]


def measure(key, rows, stats, prior):
    panel, model = key
    x = budget(rows)
    n, e = x.n, x.e
    d, l, u = bounds(rows)
    assert l == x.s - x.g_empty
    kstar = next((k for k, low, high in x.scan(u) if low > high), None)
    r = Risk(x, sum(z["Q"] < z["I"] for z in rows if z["E"]))
    safe = r.threshold()
    joint = joint_quota(x, sum(z["Q"] < z["I"] for z in rows if z["E"]), u)
    assert joint == (max(kstar, safe) if kstar and safe else None)
    assert kstar is None or all(lo > hi for k, lo, hi in x.scan(u) if k >= kstar)
    fmt = lambda f: round(float(f), 7)
    loss = lambda k: fmt(r.loss(k)) if k is not None else None
    stats["risk"].append(
        [
            *key,
            n,
            e,
            x.s,
            x.g_empty,
            x.g_other,
            kstar,
            str(x.lower(kstar)) if kstar else None,
            loss(kstar),
            safe,
            loss(safe - 1) if safe else None,
            loss(safe),
            joint,
        ]
    )
    if panel == "bird":
        prior[model] = (n, kstar, safe)
    if panel == "reserved":
        nd, ks, k95 = prior[model]
        for tag, k0 in zip(("expected", "safe"), (ks, k95)):
            k = (n * k0 + nd - 1) // nd
            stats["transfer"].append(
                [
                    *key,
                    tag,
                    k0,
                    nd,
                    k,
                    n,
                    str(x.lower(k)),
                    min(k, u),
                    int(x.lower(k) > min(k, u)),
                    loss(k),
                ]
            )
    sub = [z for z in rows if z["E"]]
    legitimate = [z for z in sub if z["legit"]]
    other = [z for z in sub if z["valid"] and not z["legit"]]
    assert all(z["I"] == z["legit"] for z in sub)
    for old in ("I", "bestIM"):

        def delta(z):
            return z["Q"] - (z["I"] if old == "I" else max(z["I"], z["M"]))

        rel = sum(map(delta, other))
        bad = -sum(map(delta, legitimate))
        cutoff = None
        if legitimate and other:
            win = Fraction(rel, len(other))
            harm = Fraction(bad, len(legitimate))
            if win > 0:
                cutoff = fmt(win / (win + harm))
        stats["mixture"].append([*key, old, len(other), len(legitimate), rel, bad, cutoff])
    if panel != "reserved":
        changes = [r["joint"] - r["I"] for r in rows]
        stats["checks"].append(
            [*key, e, n, sum(d * r["E"] for d, r in zip(changes, rows)), sum(changes)]
        )
    for name in (
        "uniform",
        "distance",
        "length",
        "forest",
        "E",
        "all",
        "none",
        "M",
        "F",
        "C",
        "joint",
    ):
        if name in ("M", "F", "C", "joint"):
            selection = [z["E"] for z in rows]
            action = name
        else:
            selection = (
                [int(name == "all")] * n
                if name in ("all", "none")
                else select([z[name] for z in rows], e)
            )
            action = "Q"

        def total(key):
            return sum(w * z[key] for w, z in zip(selection, rows))

        gain = total(action) - total("I")
        cost = [
            sum(
                z["actions"]["I"][idx] + w * (z["actions"][action][idx] - z["actions"]["I"][idx])
                for w, z in zip(selection, rows)
            )
            for idx in (1, 2)
        ]
        if name == "forest":
            for z, w in zip(rows, selection):
                z["difference"] = (z["E"] - w) * (z["Q"] - z["I"])
            stats["paired"].append(
                [
                    *key,
                    fmt(x.s - gain),
                    *interval(rows, lambda z: z["difference"]),
                    *interval(rows, lambda z: z["E"] * (z["Q"] - z["M"])),
                ]
            )
        stats["selection"].append(
            [
                *key,
                name,
                sum(selection),
                fmt(total("E")),
                fmt(gain),
                fmt(sum(z["I"] for z in rows) + gain),
                *[fmt(v) for v in cost],
            ]
        )
        if name in ("E", "all", "uniform", "forest"):
            stats["probe"].append(
                [*key, name, fmt(total("probe_rows")), fmt(total("ticks")), fmt(total("ns") / 1e6)]
            )
    for label, subset, wide in [("standard", rows, False), ("drop_order_too", rows, True)]:
        d0, l0, u0 = bounds(subset, wide)
        assert l0 == l
        k = next((k for k, lo, hi in x.scan(u0) if lo > hi), None)
        stats["margin"].append(
            [
                *key,
                label,
                n,
                e,
                d0,
                l0,
                u0,
                l0 - u0,
                fmt(100 * (l0 - u0) / n),
                k,
                *interval(subset, lambda z: z["L"] - z["U"]),
                *interval(subset, lambda z: z["L"] - z["U"], 0.0125),
            ]
        )
    if panel != "reserved":
        dims = json.loads((HERE.parent / "repair_e14/dimensions.json").read_text())[panel]
        large = [z for z in rows if not dims[z["db"]]["fits"]]
        stats["large"].append([*key, len(large), sum(z["E"] for z in large), *bounds(large)])
        source = DATA / f"{panel}_{model}.jsonl.gz"
        if not source.exists():
            return
        sweep = dict(records(source))
        assert set(sweep) == set(z["idx"] for z in rows)
        for cap in CAPS:
            sub = []
            fail = 0
            for z in rows:
                diff, q, c, f = sweep[z["idx"]][cap]
                assert (q is not None or not (z["E"] or diff)) and (c is not None or not diff)
                if cap == CAPS[-1]:
                    assert (diff, q, c) == (z["D"], z["Q"], z["C"])
                # Only necessary actions are collected. A missing term has
                # zero coefficient and never represents an inferred outcome.
                left = (q - max(z["I"], z["M"])) if z["E"] else 0
                right = int(c > q) if diff else 0
                net = q - z["I"] if z["E"] else 0
                sub.append(dict(db=z["db"], d=diff, l=left, u=right, net=net))
                fail += f
            changed, lower, upper, net = [sum(z[j] for z in sub) for j in ("d", "l", "u", "net")]
            if cap == CAPS[-1]:
                assert (changed, lower, upper) == (d, l, u)
            stats["caps"].append(
                [
                    *key,
                    cap,
                    n,
                    changed,
                    net,
                    lower,
                    upper,
                    lower - upper,
                    fail,
                    *interval(sub, lambda z: z["l"] - z["u"]),
                ]
            )


HEAD = {
    "checks": "e N on_empty all",
    "screen": "requests pair both N dbs e unverifiable legit",
    "selection": "rule K overlap_E gain hits statements tokens",
    "risk": "N e s a b Kstar L_at_star risk_at_star K95 risk_previous risk_at_95 joint",
    "transfer": "target original_K original_N K N L_K U_K strict_crossing loss_probability",
    "mixture": "old ref_nonempty ref_empty net_nonempty harm_empty breakeven",
    "margin": "scenario N e D L U gap pp Kstar lo95 hi95 lo9875 hi9875",
    "large": "N e D L U",
    "probe": "rule rows progress_callbacks ms",
    "caps": "cap N D s L U gap failures lo95 hi95",
    "paired": "E_minus_forest lo95_pp hi95_pp Q_minus_M_lo95_pp Q_minus_M_hi95_pp",
}


def run(folder, partial=False):
    tr.check_inputs()
    folder.mkdir(exist_ok=True, parents=True)
    stats = defaultdict(list)
    prior = {}
    ft = {tuple(x[:4]): x[4:] for x in records(DATA / "features.jsonl.gz")}
    rf = {tuple(x[:4]): x[4] for x in records(DATA / "forest.jsonl.gz")}
    assert set(ft) == set(rf)
    with gzip.open(DATA / "probe.csv.gz", "rt") as f:
        times = {(s["panel"], s["model"], int(s["id"])): s for s in csv.DictReader(f)}
    for panel, model in product(PANELS, tr.MODELS):
        if partial and panel == "reserved" and not (DATA / f"reserved_{model}.jsonl.gz").exists():
            continue
        rows = rows_for(panel, model, ft, rf, times, stats)
        measure((panel, model), rows, stats, prior)
    if not partial:
        assert len(stats["risk"]) == 6 and len(stats["caps"]) == 16
        assert sum(r[5] for r in stats["screen"]) == len(ft) == len(times)
    for name, rows in stats.items():
        with (folder / (name + ".csv")).open("w") as f:
            writer = csv.writer(f, lineterminator="\n")
            writer.writerow(["panel", "model", *HEAD[name].split()])
            for row in rows:
                assert len(row) == 2 + len(HEAD[name].split())
                writer.writerow(row)


if __name__ == "__main__":
    run(Path(sys.argv[1]), "--partial" in sys.argv)
