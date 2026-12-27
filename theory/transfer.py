"""Policy replacement on frozen SQL histories. Run with Python 3.12 from any directory.

No inference, new execution, policy fitting, or reference SQL is needed.
All oracle quantities are retrospective. See the reproduction guide in paper/README.md.
"""

import argparse
import csv
import gzip
import hashlib
import json
import random
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction
from math import isqrt
from pathlib import Path

HERE = Path(__file__).resolve().parent
PAPER = HERE.parent / "paper"
PANELS = ("bird", "spider")
MODELS = ("32B", "Gemma31B")
DRAWS, SEED = 4000, 20261227


def check_inputs():
    for line in (PAPER / "inputs.sha256").read_text().splitlines():
        want, relative = line.split()
        with (PAPER.parent / relative).open("rb") as src:
            assert hashlib.file_digest(src, "sha256").hexdigest() == want, relative


def load(panel, model):
    with gzip.open(PAPER / "data" / f"{panel}_{model}.jsonl.gz", "rt") as f:
        return list(map(json.loads, f))


@dataclass(frozen=True)
class Trace:
    """No label. Equality of answer IDs is local to one request and model."""

    db: str
    group: int
    index: int
    empty: bool
    different: bool
    i: int
    m: int
    q: int
    c: int
    b: int

    @property
    def key(self):
        return self.db, self.group

    @property
    def active(self):
        return (self.empty and not self.i == self.q == self.m) or (
            self.different and self.c != self.q
        )

    def coefficient(self, answer):
        access = int(self.empty) * (int(self.q == answer) - int(answer in (self.i, self.m)))
        loss = int(self.different and self.c != self.q and self.c == answer)
        return access - loss

    def range(self):
        # None represents a label outside the four returned bags.
        xs = [self.coefficient(y) for y in (self.i, self.m, self.q, self.c, None)]
        return min(xs), max(xs)


def same_fields(branch):
    """Compare the two sets before any examples or answers are observed."""
    sz = branch["sizes"]
    return not sz or sz["q"] == sz["c"] == sz["both"]


def clip(action, different):
    """Keep the request's review slot, restricting C to the field set of Q."""
    return "Q" if action == "C" and different else action


def override(empty, actions, k=None, rng=None):
    """Algorithm 1. Modify an I/M schedule using the two-result signal and quota.

    With no quota, this can be run on one request. A batch quota requires all
    trigger bits and the planned I/M calls before any new probe is issued.
    """
    assert len(empty) == len(actions) and set(actions) <= {"I", "M"}
    if k is None:
        return ["Q" if e else a for e, a in zip(empty, actions, strict=True)]
    assert actions.count("M") <= k <= len(empty)
    if rng is None:
        rng = random.Random()
    targets = [i for i, e in enumerate(empty) if e]
    other = [i for i, e in enumerate(empty) if not e and actions[i] == "M"]
    out = ["I"] * len(empty)
    for i in rng.sample(targets, min(k, len(targets))):
        out[i] = "Q"
    for i in rng.sample(other, min(len(other), max(0, k - len(targets)))):
        out[i] = "M"
    return out


def observe(row):
    pool = row["pool"]
    eligible = len(pool) >= 2 and pool[0][0] is not None and pool[0][:2] == pool[1][:2]
    assert eligible == ("pair" in row)
    if not eligible:
        return None
    branch = row["pair"]
    assert pool[0][2] == pool[1][2] and not branch["early"]
    empty = pool[0][2] == 0
    if empty:
        # Additional property of this log, not assumed for all SQL pools.
        assert all(bag is None or (n == 0 and bag == pool[0][0]) for bag, _, n in pool)
    answers = branch["answers"]
    ids = tuple(answers[a][0] for a in "IMQCB")
    assert None not in ids and ids[0] == pool[0][0] and answers["I"][1] == 2
    assert all(2 <= answers[a][1] <= 4 for a in "IMQCB")
    diff = not same_fields(branch)
    assert diff == (branch["kind"] == "set")
    if not diff:
        assert branch["prompts"]["Q"] == branch["prompts"]["B"] and ids[2] == ids[4]
    t = Trace(row["db"], row["verified_group"], row["id"], empty, diff, *ids)
    lo, hi = t.range()
    assert t.active == (lo != hi)
    return t


def label_plan(traces):
    """Select all necessary group keys without reading outcomes or projection flags."""
    return {t.key for t in traces if t.active}


def audit(traces_by_model, lookup):
    """Fetch one common reference per group, represented by a vector of local IDs."""
    plan = defaultdict(list)
    for model, traces in traces_by_model.items():
        for t in traces:
            if t.active:
                plan[t.key].append((model, t))
    margins = Counter()
    for key, items in plan.items():
        answers = lookup(key, [(model, t.index) for model, t in items])
        for (model, t), gold in zip(items, answers, strict=True):
            margins[model] += t.coefficient(gold)
    return margins


def supervised(t, r):
    # The following full-label pass checks the blinded plan and computes diagnostics.
    y = r["reference"]
    i, m, q, c, b = [int(y == a) for a in (t.i, t.m, t.q, t.c, t.b)]
    z = max(i, m, int(r["recoverable"]))
    assert not t.empty or z == max(i, m)
    x = int(t.empty) * (q - z)
    u = int(t.different and c > q)
    assert x - u == t.coefficient(y)
    f = int(t.q == y) if clip("C", t.different) == "Q" else c
    assert max(0, c - f) == u
    return {
        "i": i,
        "m": m,
        "q": q,
        "c": c,
        "b": b,
        "z": z,
        "f": f,
        "x": x,
        "u": u,
        "gap": x - u,
        "z_nonempty": (1 - int(t.empty)) * (q - z),
        "u_with_b": int(t.different and max(b, c) > q),
        "u_any": int(t.different and t.c != t.q),
        "empty": int(t.empty),
        "different": int(t.different),
        "q_empty_win": int(t.empty and q > z),
        "q_empty_loss": int(t.empty and q < z),
        "active": int(t.active),
        "drift": int(r["replay_issue"]),
        "verified": int(y is not None),
    }


@dataclass(frozen=True)
class Budget:
    """Exact worst expected surplus of the specified rewrite over all I/M schedules."""

    n: int
    e: int
    s: int
    g_empty: int
    g_other: int
    loss_other: int

    def scan(self, u):
        """Algorithm 2. Yield (K, L_K, U_K) in order using constant working space."""
        n, e, s = self.n, self.e, self.s
        g, b = self.g_empty, self.g_other
        r = n - e - self.loss_other
        p = 0
        yield 0, Fraction(0), 0
        for k in range(1, n + 1):
            if k <= e:
                lower = Fraction(k * s, e) - min(k, g + b)
            else:
                t = k - e
                h = min(k - g, n - e)
                # The integer peak moves right at most sqrt(2)*n times in total.
                while (p + 1) ** 2 <= t * (b + r):
                    p += 1
                displaced = Fraction(0)
                for m in (r, h, p, p + 1):
                    if t < m <= h:
                        top = min(m, b) - max(0, m - r)
                        displaced = max(displaced, Fraction((m - t) * top, m))
                lower = s - g - displaced
            yield k, lower, min(k, u)

    def lower(self, k):
        """Compute a single quota independently using integer square root."""
        assert 0 <= k <= self.n
        if k <= self.e:
            return (Fraction(k * self.s, self.e) if self.e else Fraction(0)) - min(
                k, self.g_empty + self.g_other
            )
        spare = k - self.e
        # m counts scheduled M calls outside the empty group. For m > spare
        # the lost surplus grows by at most one per extra call, so there is
        # no benefit to sacrificing inside gains once m reaches k - g_empty.
        outside = self.n - self.e
        end = min(k - self.g_empty, outside)
        r = outside - self.loss_other
        peak = isqrt(spare * (r + self.g_other))
        # Nondecreasing to r, then concave. Include m=0 via the initial value.
        num, den = self.g_empty, 1
        for m in (r, end, peak, peak + 1):
            if not spare < m <= end:
                continue
            top = min(m, self.g_other) - max(0, m - r)
            val = self.g_empty * m + (m - spare) * top
            if val * den > num * m:
                num, den = val, m
        return self.s - Fraction(num, den)


def quota(traces, entries):
    def delta(j):
        return j["m"] - j["i"]

    return Budget(
        len(entries),
        sum(t.empty for t in traces),
        sum(j["q"] - j["i"] for j in entries if j["empty"]),
        sum(delta(j) > 0 and j["empty"] for j in entries),
        sum(delta(j) > 0 and not j["empty"] for j in entries),
        sum(delta(j) < 0 and not j["empty"] for j in entries),
    )


def sensitivity(traces, entries):
    # Same scheme as E13: pair by request, resample databases. Descriptive only.
    counts, totals, duplicates = Counter(), Counter(), Counter(t.key for t in traces)
    for t, j in zip(traces, entries, strict=True):
        counts[t.db] += 1
        totals[t.db] += j["gap"]
    groups = sorted(counts)
    n, agg = len(traces), sum(totals.values())
    rng = random.Random(SEED)
    values = []
    for _ in range(DRAWS):
        sample = rng.choices(groups, k=len(groups))
        values.append(
            100 * sum(map(totals.__getitem__, sample)) / sum(map(counts.__getitem__, sample))
        )
    values.sort()

    def pct(p):
        pos = p * (DRAWS - 1)
        ix = int(pos)
        return round(values[ix] + (pos - ix) * (values[ix + 1] - values[ix]), 5)

    def filtered(sub):
        return round(100 * sum(j["gap"] for j in sub) / len(sub), 5)

    return {
        "databases": len(groups),
        "gap_pp": filtered(entries),
        "p00625": pct(0.00625),
        "p99375": pct(0.99375),
        "min_drop_one_db_pp": round(
            min(100 * (agg - totals[d]) / (n - counts[d]) for d in groups), 5
        ),
        "unique_ref_weight_pp": round(
            100
            * sum(j["gap"] / duplicates[t.key] for t, j in zip(traces, entries, strict=True))
            / len(duplicates),
            5,
        ),
        "no_replay_issue_pp": filtered([j for j in entries if not j["drift"]]),
        "verified_only_pp": filtered([j for j in entries if j["verified"]]),
    }


def main_upper(rows):
    # Only assess clipping here. The agreement trigger does not belong to this path.
    t = Counter()
    for r in rows:
        a = r["main"]
        assert (a["kind"] == "set") == (not same_fields(a))
        y = r["reference"]
        q, b, c = [int(y is not None and a["answers"]["safe_" + arm][0] == y) for arm in "QBC"]
        t.update({"Q": q, "B": b, "C": c})
        if same_fields(a):
            assert q == b
            t["F"] += c
        else:
            t.update({"changed": 1, "F": q, "U": int(c > q), "U_with_B": int(max(c, b) > q)})
    return {col: t[col] for col in ("Q", "B", "C", "F", "changed", "U", "U_with_B")}


def check_audit(traces, records):
    """Simulate shared lookups and verify the chosen keys before the full-label pass."""
    joint = [t for group in traces.values() for t in group]
    plan = label_plan(joint)
    seen = set()

    def lookup(key, queries):
        # The export uses unrelated local bag IDs, even for the same reference.
        # Simulate one group query by revealing only its requested local encodings.
        assert key not in seen and key in plan
        seen.add(key)
        items = [records[model][index] for model, index in queries]
        assert all((r["db"], r["verified_group"]) == key for r in items)
        return [r["reference"] for r in items]

    margins = audit(traces, lookup)
    assert seen == plan
    return margins, joint, len(plan)


def outputs():
    check_inputs()
    report = defaultdict(list)
    for panel in PANELS:
        records = {m: load(panel, m) for m in MODELS}
        for left, right in zip(*records.values(), strict=True):
            assert all(
                left[field] == right[field] for field in ("db", "id", "source", "verified_group")
            )
        traces = {
            m: [s for r in data if (s := observe(r)) is not None] for m, data in records.items()
        }
        margins, joint, required = check_audit(traces, records)
        report["audit"].append(
            {
                "panel": panel,
                "records": len(joint),
                "distinct_ids": len({t.index for t in joint}),
                "groups": len({t.key for t in joint}),
                "active": sum(t.active for t in joint),
                "active_ids": len({t.index for t in joint if t.active}),
                "required_groups": required,
            }
        )
        for model, items in traces.items():
            tag = {"panel": panel, "model": model}
            rows = records[model]
            assert all(r["id"] == k for k, r in enumerate(rows))
            margin = margins[model]
            values = [supervised(t, rows[t.index]) for t in items]

            def subtotal(name, rows=values):
                return sum(j[name] for j in rows)

            assert subtotal("gap") == margin
            q = quota(items, values)
            assert q.lower(q.n) == subtotal("x")
            u = subtotal("u")
            report["agreement"].append(
                dict(
                    **tag,
                    n=q.n,
                    empty=q.e,
                    z_empty=sum(j["z"] for j in values if j["empty"]),
                    q_empty=sum(j["q"] for j in values if j["empty"]),
                    won=subtotal("q_empty_win"),
                    lost=subtotal("q_empty_loss"),
                    L=subtotal("x"),
                    U=u,
                    margin=margin,
                    U_with_B=subtotal("u_with_b"),
                    U_any_label=subtotal("u_any"),
                    Q_minus_Z_nonempty=subtotal("z_nonempty"),
                    Q_minus_Z_all=subtotal("z_nonempty") + subtotal("x"),
                    F=subtotal("f"),
                    C=subtotal("c"),
                    changed=subtotal("different"),
                    active=subtotal("active"),
                    groups=len(label_plan(items)),
                )
            )
            report["sensitivity"].append(dict(**tag, **sensitivity(items, values)))
            report["guarded"].append(dict(**tag, n=len(rows), **main_upper(rows)))
            # Materialize the curve for the exported report. The scan itself streams.
            points = []
            start = None
            for k, score, upper in q.scan(u):
                points.append(score)
                if start is None and score > upper:
                    start = k
                if start is not None:
                    assert score > upper, (tag, k)
                report["curve"].append(
                    dict(
                        **tag,
                        K=k,
                        L_numerator=score.numerator,
                        L_denominator=score.denominator,
                        U=upper,
                    )
                )
            # All four recorded groups cross strictly at a positive quota.
            assert start is not None and start > 0, tag
            report["quotas"].append(
                dict(
                    **tag,
                    **vars(q),
                    U=u,
                    threshold=start,
                    threshold_pct=round(100 * start / q.n, 5),
                    before=str(points[start - 1]),
                    at=str(points[start]),
                    at_empty=str(points[q.e]),
                    at_ten_pct=str(points[(q.n + 9) // 10]),
                    at_all=str(points[q.n]),
                )
            )
    return report


def save_outputs(report, folder):
    folder.mkdir(parents=True, exist_ok=False)
    for name, rows in report.items():
        with (folder / (name + ".csv")).open("w", newline="") as dst:
            writer = csv.DictWriter(dst, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def run():
    if not __debug__:
        raise SystemExit("Use Python without -O so all checks run.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="write tables to a new directory")
    args = parser.parse_args()
    report = outputs()
    if args.out:
        save_outputs(report, args.out)
    for name, result in report.items():
        if name != "curve":
            print(name)
            print(*result[0].keys(), sep="\t")
            for row in result:
                print(*row.values(), sep="\t")


if __name__ == "__main__":
    run()
