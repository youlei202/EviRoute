"""Pay all first-state observations before deciding whether to repair; no SQL budget bypass."""

import argparse
import collections
import csv
import gzip
import hashlib
import itertools
import json
import random
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATUSES = ("correct", "wrong", "abstain")
BUDGETS = ("existing", "total")
POLICIES = ("raw", "repair")
GUARDS = ("all", "trigger", "missing", "strict", "strict_both", "trigger_missing", "trigger_strict")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    with gzip.open(path, "rt") as f:
        yield from map(json.loads, f)


def lookup(record):
    return tuple(record[k] for k in ("model", "db", "id", "repair"))


def event_key(record):
    return (*lookup(record), record["ref"], record["state"])


def observe(strings, answers):
    """The actual gate can see only the SQL strings and their state-zero receipts."""
    prior = {}
    trace = []
    local = {}
    for s, a in zip(strings, answers, strict=True):
        if s in prior:
            continue
        prior[s] = len(trace)
        y = None if not a else local.setdefault(a["label"], len(local))
        trace.append(["obs", prior[s], y])
    vals = [step[-1] for step in trace]
    gate = bool(len(vals) > 1 and None not in vals and len(set(vals)) == 1)
    return gate, prior, trace


def replay(ev, strings, prior, trace, limit):
    """The archived prefix controller is followed only up to the next unpaid action."""
    trace = trace.copy()
    paid = extra = asks = 0
    status = "abstain"
    assert ev["mode"] == "prefix_2" and 0 <= ev["extra"] <= 1
    if ev["extra"]:
        if limit == 0:
            return dict(trace=trace, paid=paid, extra=extra, asks=asks, status=status)
        trace.append(["probe"])
        extra = paid = 1
    for step in ev["trace"]:
        if step[0] == "exec":
            _, q, side, _ = step
            if side == 0 and strings[q] in prior:
                trace.append(["cache", q, side, prior[strings[q]]])
                continue
            if paid == limit:
                break
            paid += 1
        elif step[0] == "ask":
            asks += 1
        elif step[0] == "give":
            status = ev["status"]
        else:
            raise ValueError(step)
        trace.append(step)
    assert 0 <= paid <= limit
    return dict(trace=trace, paid=paid, extra=extra, asks=asks, status=status)


def group_after_scoring(row, j, s, gate):
    target = row["refs"][j][s]
    sig = {
        q: tuple(y["label"] if y else None for y in pair)
        for q, pair in zip(row["queries"], row["table"], strict=True)
    }
    observations = {p[s] for p in sig.values()}
    missing = target not in observations
    strict = missing and len(sig) >= 2 and len(observations) == 1 and None not in observations
    both = strict and all(None not in p for p in sig.values()) and len(set(sig.values())) == 1
    assert not both or gate
    mask = [True, gate, missing, strict, both, gate and missing, gate and strict]
    return [k for k, z in zip(GUARDS, mask, strict=True) if z]


def emit(path, records):
    with path.open("w") as f:
        out = csv.DictWriter(f, fieldnames=records[0].keys(), lineterminator="\n")
        out.writeheader()
        out.writerows(records)


def evaluate(source, out):
    info = json.loads((source / "run.json").read_text())
    assert info["code"]["repair.py"] == sha(HERE / "repair.py")
    out.mkdir(exist_ok=True, parents=True)
    raw = {}
    queries = {}
    for row in read(source / "receipts.jsonl.gz"):
        if row["kind"] not in POLICIES:
            continue
        k = lookup(row)
        if row["kind"] == "raw":
            raw[k] = row
        queries[k, row["kind"]] = row["queries"]
    assert len(queries) == 2 * len(raw) == info["n"] * 8
    # Gate computation precedes loading alternate-state controller traces.
    gates = {k: observe(row["queries"], (p[0] for p in row["table"])) for k, row in raw.items()}
    library = {}
    for ev in read(source / "events.jsonl.gz"):
        if ev["kind"] not in POLICIES or ev["mode"] != "prefix_2":
            continue
        i = event_key(ev)
        assert (i, ev["kind"]) not in library
        library[i, ev["kind"]] = ev
    assert len(library) == 2 * 4 * len(raw)
    totals = collections.defaultdict(collections.Counter)
    transitions = collections.defaultdict(collections.Counter)
    per_db = collections.defaultdict(collections.Counter)
    records = 0
    with gzip.GzipFile(str(out / "events.jsonl.gz"), "wb", mtime=0) as f:
        for k, r in raw.items():
            gate, prior, trace = gates[k]
            observed = len(prior)
            assert observed <= 4 and len(trace) == observed
            for j, s, b in itertools.product((0, 1), (0, 1), BUDGETS):
                limit = 4 if b == "existing" else 4 - observed
                pair = {}
                for policy in POLICIES:
                    chosen = policy if gate else "raw"
                    rec = library[(*k, j, s), chosen]
                    pair[policy] = replay(rec, queries[k, chosen], prior, trace, limit)
                if not gate:
                    assert pair["raw"] == pair["repair"]
                tags = group_after_scoring(r, j, s, gate)
                for policy, row in pair.items():
                    total = observed + row["paid"]
                    assert total <= (8 if b == "existing" else 4)
                    key = {h: r[h] for h in ("model", "id", "db", "repair")}
                    ev = dict(
                        **key,
                        ref=j,
                        state=s,
                        trigger=gate,
                        group=tags,
                        policy=policy,
                        budget=b,
                        observed=observed,
                        total=total,
                        **row,
                    )
                    f.write((json.dumps(ev, separators=(",", ":")) + "\n").encode())
                    records += 1
                    for group in tags:
                        c = totals[b, policy, group]
                        c.update(
                            n=1,
                            observed=observed,
                            total=total,
                            paid=row["paid"],
                            asks=row["asks"],
                            probes=row["extra"],
                        )
                        c[row["status"]] += 1
                before, after = (pair[z]["status"] for z in POLICIES)
                for g in tags:
                    transitions[b, g][before + "_to_" + after] += 1
                    per_db[b, g, r["db"]].update(
                        n=1, delta=int(after == "correct") - int(before == "correct")
                    )
    assert records == info["n"] * 16 * 4
    stats = []
    contrast = []
    dbs = sorted({r["db"] for r in raw.values()})
    rng = random.Random(20261227)
    boot = [rng.choices(range(len(dbs)), k=len(dbs)) for _ in range(4000)]
    for b, g in itertools.product(BUDGETS, GUARDS):
        st = totals[b, "raw", g]
        en = totals[b, "repair", g]
        n = st["n"]
        assert en["n"] == n
        for pol in POLICIES:
            v = totals[b, pol, g]
            assert sum(v[k] for k in STATUSES) == n
            keys = (*STATUSES, "observed", "probes", "paid", "total", "asks")
            stats.append(
                dict(
                    model=info["model"],
                    budget=b,
                    group=g,
                    policy=pol,
                    n=n,
                    **{k: v[k] for k in keys},
                    accuracy=round(100 * v["correct"] / n, 4) if n else "",
                    mean_paid=round(v["paid"] / n, 4) if n else "",
                    mean_total=round(v["total"] / n, 4) if n else "",
                )
            )
        change = transitions[b, g]
        assert n == sum(change.values())
        delta = en["correct"] - st["correct"]
        diffs = [per_db[b, g, d]["delta"] for d in dbs]
        counts = [per_db[b, g, d]["n"] for d in dbs]
        assert sum(diffs) == delta and sum(counts) == n
        vals = [
            100 * sum(diffs[i] for i in ids) / size
            for ids in boot
            if (size := sum(counts[i] for i in ids))
        ]
        cut = statistics.quantiles(vals, n=40, method="inclusive") if len(vals) > 1 else []
        contrast.append(
            dict(
                model=info["model"],
                budget=b,
                group=g,
                n=n,
                diff=delta,
                delta_pp=round(100 * delta / n, 4) if n else "",
                lo=round(cut[0], 4) if cut else "",
                hi=round(cut[-1], 4) if cut else "",
                wins=sum(d > 0 for d in diffs),
                losses=sum(d < 0 for d in diffs),
                **{
                    x + "_to_" + y: change[x + "_to_" + y]
                    for x, y in itertools.product(STATUSES, repeat=2)
                },
            )
        )
    emit(out / "results.csv", stats)
    emit(out / "paired.csv", contrast)
    emit(
        out / "by_db.csv",
        [
            dict(model=info["model"], budget=b, group=g, db=db, n=c["n"], diff=c["delta"])
            for (b, g, db), c in sorted(per_db.items())
        ],
    )
    meta = {
        "model": info["model"],
        "split": info["split"],
        "n": info["n"],
        "events": records,
        "files": {
            name: sha(source / name)
            for name in ("run.json", "events.jsonl.gz", "receipts.jsonl.gz")
        },
        "code": sha(Path(__file__)),
        "repair": info["code"]["repair.py"],
    }
    (out / "run.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
    print(info["model"], info["split"], records, "actions replayed by episodes and budgets")
    for r in contrast:
        if r["group"] in ("all", "trigger", "missing", "strict", "strict_both"):
            print(
                *(
                    r[k]
                    for k in (
                        "budget",
                        "group",
                        "n",
                        "diff",
                        "delta_pp",
                        "wrong_to_correct",
                        "correct_to_wrong",
                    )
                )
            )


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("source", type=Path)
    args.add_argument("out", type=Path)
    p = args.parse_args()
    evaluate(p.source, p.out)
