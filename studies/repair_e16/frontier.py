"""Recompute the post hoc field budgets and exact review-slot thresholds."""

from collections import Counter
import csv
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from studies.repair_e15 import evaluate as ev
from theory import transfer as tr
from theory.risk import Risk, fixed_risk

LIMIT = Fraction(1, 20)
FULL = ev.CAPS[-1]
EXAMPLE = ("spider", "32B", "2x8")


def histories(panel, model, pred):
    """Match the two-draft histories to the original and smaller-cap probes."""
    reserved = panel == "reserved"
    if reserved:
        original = ev.records(ev.DATA / f"reserved_{model}.jsonl.gz")
        sweep = {}
    else:
        original = tr.load(panel, model)
        sweep = dict(ev.records(ev.DATA / f"{panel}_{model}.jsonl.gz"))
    rows = []
    for r in original:
        pool = r["pool"]
        pair = len(pool) >= 2 and pool[0][0] is not None and pool[0][:2] == pool[1][:2]
        assert pair == (("answers" if reserved else "pair") in r)
        if not pair:
            continue
        a = r if reserved else r["pair"]
        answers = a["answers"]
        assert answers["I"][0] == pool[0][0] and all(answers[k][0] for k in "IMQC")
        i, m, q, c = [int(answers[k][0] == r["reference"]) for k in "IMQC"]
        change = r["d"] if reserved else int(a["kind"] == "set")
        full = [change, q, c, 0]
        caps = {FULL: full} if reserved else sweep.pop(r["id"])
        assert caps[FULL] == full
        key = (panel, model, r["db"], r["id"])
        rows.append(
            dict(
                idx=r["id"],
                db=r["db"],
                E=pool[0][2] == 0,
                I=i,
                M=m,
                d=m - i,
                score=pred.pop(key),
                caps=caps,
            )
        )
    assert not sweep and len({r["idx"] for r in rows}) == len(rows)
    return rows


def at_cap(rows, cap):
    """Only Q on E and both Q and C on D enter any of the quota calculations."""
    counts = Counter()
    upper = 0
    for z in rows:
        changed, q, c, failures = z["caps"][cap]
        assert not failures
        if changed:
            assert q in (0, 1) and c in (0, 1)
        if z["E"]:
            assert q in (0, 1)
            counts[q - z["I"]] += 1
        penalty = int(changed and c > q)
        upper += penalty
        left = q - max(z["I"], z["M"]) if z["E"] else 0
        z[cap] = left - penalty
    inside = Counter(z["d"] for z in rows if z["E"])
    outside = Counter(z["d"] for z in rows if not z["E"])
    effects = (counts[1], counts[0], counts[-1])
    x = tr.Budget(
        len(rows), counts.total(), counts[1] - counts[-1], inside[1], outside[1], outside[-1]
    )
    assert x.e == inside.total() and sum(z[cap] for z in rows) == x.s - x.g_empty - upper
    return x, effects, upper


def pct(prob):
    return round(float(100 * prob), 8)


def before_at(risks, k):
    if k is None:
        return None, None
    assert risks[k] <= LIMIT
    if k > 1:
        assert risks[k - 1] > LIMIT
    return pct(risks[k - 1]), pct(risks[k])


def threshold(risks):
    """Last violation plus one. No monotonicity assumption on fixed queues."""
    last = max((k for k, r in enumerate(risks) if r > LIMIT), default=0)
    return last + 1 if last + 1 < len(risks) else None


def profile(key, x, effects, u, tables):
    """Recheck the threshold algorithms against a scan of all recorded quotas."""
    panel, model, cap = key
    safety = Risk(x, effects[2])
    # With a worst-case incumbent both strict events fail surely at K <= U,
    # since stopping is an admissible incumbent and its gain cannot exceed K.
    advantage = Risk(x, effects[2], target=u + 1)
    ks = None
    ordinary, strict = [], []
    for k, lo, hi in x.scan(u):
        if ks is None and lo > hi:
            ks = k
        if ks is not None:
            assert lo > hi
        ordinary.append(safety.loss(k))
        strict.append(advantage.loss(k))
        assert ordinary[-1] <= strict[-1]
        if k <= u:
            assert strict[-1] == 1
        if key == EXAMPLE:
            tables["example"].append(
                dict(
                    K=k,
                    L_K=round(float(lo), 9),
                    U_K=hi,
                    R_at_pct=pct(ordinary[-1]),
                    strict_at_pct=pct(strict[-1]),
                )
            )
    safe, strong = safety.threshold(LIMIT), advantage.threshold(LIMIT)
    assert safe == threshold(ordinary) and strong == threshold(strict)
    lower = x.s - x.g_empty
    assert (ks is not None) == (strong is not None) == (lower > u)
    joint = max(ks, safe) if ks is not None and safe is not None else None
    rb, ra = before_at(ordinary, safe)
    sb, sa = before_at(strict, strong)
    result = dict(
        panel=panel,
        model=model,
        cap=cap,
        N=x.n,
        e=x.e,
        s=x.s,
        losses=effects[2],
        L=lower,
        U=u,
        G=lower - u,
        Kstar=ks,
        K95=safe,
        joint=joint,
        strict_over_U_95=strong,
        R_at_Kstar_pct=pct(ordinary[ks]) if ks else None,
        R_before_pct=rb,
        R_at_pct=ra,
        strict_at_Kstar_pct=pct(strict[ks]) if ks else None,
        strict_before_pct=sb,
        strict_at_pct=sa,
        a=x.g_empty,
        b=x.g_other,
        loss_other=x.loss_other,
        L_at_Kstar=str(x.lower(ks)) if ks else None,
        max_strict_success_pct=pct(1 - min(strict[1:])),
    )
    tables["caps"].append(result)
    return result, ordinary, strict


def transfer(model, original, x, u, ordinary, strict):
    """Apply each original BIRD fraction to reserved BIRD, rounding upward."""
    for tag in ("Kstar", "K95", "strict_over_U_95"):
        n0, k0 = original["N"], original[tag]
        k = (k0 * x.n + n0 - 1) // n0
        yield dict(
            panel="reserved",
            model=model,
            target=tag,
            original_K=k0,
            original_N=n0,
            K=k,
            N=x.n,
            L_K=str(x.lower(k)),
            U_K=min(u, k),
            R_at_pct=pct(ordinary[k]),
            strict_at_pct=pct(strict[k]),
        )


def incumbent(rows, queue, effects, u, ordinary, strict):
    """One deterministic schedule per quota. A different prefix may enter at each K."""
    e = sum(effects)
    inside = 0
    outside = Counter()
    safety = [Fraction(0)]
    advantage = [Fraction(1)]
    for k in range(1, len(rows) + 1):
        if k <= len(queue):
            z = queue[k - 1]
            if z["E"]:
                inside += z["d"]
            else:
                outside[z["d"]] += 1
        counts = (outside[1], outside[0], outside[-1])
        safety.append(fixed_risk(effects, k, inside, counts))
        # Against a specified schedule removing harmful reviews can itself
        # improve the score. Use U_K at every quota, including K < U.
        advantage.append(fixed_risk(effects, k, inside, counts, target=min(k, u) + 1))
        assert safety[k] <= ordinary[k] and advantage[k] <= strict[k]
        if k == e:
            old_gain = inside + outside[1] - outside[-1]
            displaced = outside.total()
    safe, strong = threshold(safety), threshold(advantage)
    rb, ra = before_at(safety, safe)
    sb, sa = before_at(advantage, strong)
    return dict(
        queue=len(queue),
        max_pct=float(100 * max(safety[1:])),
        argmax=1 + safety[1:].index(max(safety[1:])),
        K95=safe,
        old_gain_at_e=old_gain,
        outside_at_e=displaced,
        change_at_e=effects[0] - effects[2] - old_gain,
        R_before_pct=rb,
        R_at_pct=ra,
        strict_over_U_95=strong,
        strict_before_pct=sb,
        strict_at_pct=sa,
    )


def contrasts(panel, model, rows):
    """Calculate within-database contrasts before resampling entire databases."""
    for hi, lo in (
        ("6x24", "1x4"),
        ("4x12", "1x4"),
        ("6x24", "2x8"),
        ("4x12", "2x8"),
        ("6x24", "4x12"),
    ):

        def change(z):
            return z[hi] - z[lo]

        delta = sum(map(change, rows))
        r = dict(
            panel=panel,
            model=model,
            wide=hi,
            narrow=lo,
            delta=delta,
            delta_pp=round(100 * delta / len(rows), 4),
        )
        for label, alpha in (("95", 0.05), ("9875", 0.0125), ("9975", 0.0025)):
            r["lo" + label], r["hi" + label] = ev.interval(rows, change, alpha)
        yield r


def sensitivity(panel, model, cap, rows, gap):
    """Recompute G after removing each represented database, one at a time."""
    contributions = Counter()
    for r in rows:
        contributions[r["db"]] += r[cap]
    assert sum(contributions.values()) == gap
    reduced = {db: gap - value for db, value in contributions.items()}
    low, high = min(reduced.values()), max(reduced.values())

    def removed(value):
        return "|".join(sorted(db for db, rest in reduced.items() if rest == value))

    return dict(
        panel=panel,
        model=model,
        cap=cap,
        databases=len(reduced),
        G=gap,
        min_G=low,
        removed_at_min=removed(low),
        max_G=high,
        removed_at_max=removed(high),
    )


def build():
    scores = list(ev.records(HERE / "data/masked.jsonl.gz"))
    pred = {tuple(x[:4]): x[4] for x in scores}
    assert len(pred) == len(scores) == 6645 and all(-1 <= v <= 1 for v in pred.values())
    tables = {
        name: [] for name in ("caps", "transfer", "incumbent", "contrast", "example", "sensitivity")
    }
    discovery = {}
    for panel, model in product(ev.PANELS, tr.MODELS):
        rows = histories(panel, model, pred)
        for cap in [FULL] if panel == "reserved" else ev.CAPS:
            x, effects, u = at_cap(rows, cap)
            result, risk, shortfall = profile((panel, model, cap), x, effects, u, tables)
            tables["sensitivity"].append(sensitivity(panel, model, cap, rows, result["G"]))
            if cap != FULL:
                continue
            if panel == "bird":
                discovery[model] = result
            if panel == "reserved":
                tables["transfer"].extend(transfer(model, discovery[model], x, u, risk, shortfall))
            order = sorted(rows, key=lambda z: (-z["score"], z["idx"]))
            positive = [z for z in order if z["score"] > 0]
            for name, queue in (("stop", []), ("masked_pos", positive), ("masked_topK", order)):
                measures = incumbent(rows, queue, effects, u, risk, shortfall)
                tables["incumbent"].append(dict(panel=panel, model=model, old=name, **measures))
        if panel != "reserved":
            tables["contrast"].extend(contrasts(panel, model, rows))
    assert not pred
    return tables


def save(tables, directory):
    for name, rows in tables.items():
        with (directory / (name + ".csv")).open("w", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
