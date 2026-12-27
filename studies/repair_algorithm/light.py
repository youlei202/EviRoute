"""One fixed-budget diagnostic. Read both observed results before deciding to change SQL."""

import argparse
import collections
import gzip
import json
import random
import statistics

# The upstream typed multiset representation maps zero rows to sha256(repr(()) ).
from hashlib import sha256
from pathlib import Path

from sqlglot.errors import SqlglotError

from receipt_check import (
    GUARDS,
    HERE,
    STATUSES,
    emit,
    event_key,
    group_after_scoring,
    lookup,
    observe,
    read,
    replay,
    sha,
)
from repair import nocase, parse, render

EMPTY = sha256(b"()").hexdigest()


def substantive(original, revised, observed_empty):
    """No scoring data, undisclosed column IDs or second-state labels are accepted here."""
    if not revised or revised == original:
        return False
    try:
        old = parse(original)
        new = parse(revised)
        if not old or not new:
            return False
        ns = render(new)
        if ns == render(old):
            return False
        folded, _ = nocase(old)
        return bool(observed_empty or render(folded) != ns)
    except (SqlglotError, AttributeError, TypeError, KeyError, ValueError, RecursionError):
        return False


def choose(raw, observations, first_static):
    gate, prior, trace = observe(raw[:2], observations[:2])
    switch = gate and substantive(raw[0], first_static, observations[0]["label"] == EMPTY)
    return gate, bool(switch), prior, trace


def single_receipt(sql, prior, trace, exec_query, ask):
    """One-candidate case of the original complete-signature controller."""
    trace = trace.copy()
    paid = asks = 0
    known = []
    for s in (0, 1):
        val = exec_query(s)
        if s == 0 and sql in prior:
            trace.append(["cache", 0, 0, prior[sql]])
        else:
            paid += 1
            trace.append(["exec", 0, s, val])
        if val is None:
            return None, trace, paid, asks
        known.append(val)
    index = 0
    if known[0] != known[1]:
        index = ask()
        trace.append(["ask", 1, index])
        asks = 1
    trace.append(["give", known[index]])
    return known[index], trace, paid, asks


def evaluate(source, out):
    info = json.loads((source / "run.json").read_text())
    assert info["code"]["repair.py"] == sha(HERE / "repair.py")
    out.mkdir(exist_ok=True, parents=True)
    raw = {}
    static = {}
    for row in read(source / "receipts.jsonl.gz"):
        if row["kind"] == "raw":
            raw[lookup(row)] = row
        if row["kind"] == "static":
            assert not row["extra"]
            static[lookup(row)] = row
    assert raw.keys() == static.keys() and len(raw) == info["n"] * 4
    # Gate computation precedes loading any controller events.
    plans = {}
    for k, row in raw.items():
        first = static[k]["queries"][:1]
        plans[k] = choose(
            row["queries"], [pair[0] for pair in row["table"][:2]], first[0] if first else None
        )
    stats = collections.defaultdict(collections.Counter)
    transitions = collections.defaultdict(collections.Counter)
    by_db = collections.defaultdict(collections.Counter)
    done = set()
    with gzip.GzipFile(str(out / "events.jsonl.gz"), "wb", mtime=0) as f:
        for record in read(source / "events.jsonl.gz"):
            if record["kind"] != "raw" or record["mode"] != "prefix_2":
                continue
            key = event_key(record)
            k = lookup(record)
            assert key not in done
            done.add(key)
            row = raw[k]
            gate, switch, prior, trace = plans[k]
            observed = len(prior)
            before = replay(record, row["queries"], prior, trace, 4 - observed)
            assert before["status"] == record["status"]
            assert before["paid"] + observed == sum(a[0] == "exec" for a in record["trace"])
            ref = record["ref"]
            side = record["state"]
            after = before
            if switch:
                q = static[k]["queries"][0]
                outcomes = static[k]["table"][0]
                local = {}

                def execute(s, obs=outcomes, labels=local):
                    v = obs[s]
                    return labels.setdefault(v["label"], len(labels)) if v else None

                label, events, spent, asks = single_receipt(
                    q, prior, trace, execute, lambda s=side: s
                )
                truth = row["refs"][ref][side]
                status = (
                    "abstain"
                    if label is None
                    else "correct"
                    if label == local.get(truth)
                    else "wrong"
                )
                after = {"trace": events, "asks": asks, "paid": spent, "status": status}
            # The full-list strict_both stratum may have two identical first strings
            # and a distinct third. Membership therefore cannot require our two-entry gate.
            groups = group_after_scoring(row, ref, side, True)
            if not gate:
                groups = [g for g in groups if not g.startswith("trigger")]
            if switch:
                groups.append("switched")
            for g in groups:
                old = before["status"]
                new = after["status"]
                transitions[g][old + "_to_" + new] += 1
                by_db[g, row["db"]].update(n=1, diff=int(new == "correct") - int(old == "correct"))
            for pol, r in [("raw", before), ("repair", after)]:
                total = observed + r["paid"]
                assert total <= 4
                args = {a: record[a] for a in ("model", "id", "db", "repair", "ref", "state")}
                ev = {
                    **args,
                    **r,
                    "policy": pol,
                    "observed": observed,
                    "total": total,
                    "trigger": gate,
                    "replaced": switch and pol == "repair",
                    "group": groups,
                }
                f.write((json.dumps(ev, separators=(",", ":")) + "\n").encode())
                for g in groups:
                    c = stats[pol, g]
                    c.update(
                        n=1,
                        total=total,
                        paid=r["paid"],
                        observed=observed,
                        asks=r["asks"],
                        replaced=int(ev["replaced"]),
                    )
                    c[r["status"]] += 1
    assert len(done) == 16 * info["n"]
    results = []
    paired = []
    dbs = sorted({v["db"] for v in raw.values()})
    rng = random.Random(20261227)
    boot = [rng.choices(range(len(dbs)), k=len(dbs)) for _ in range(4000)]
    for g in (*GUARDS, "switched"):
        n = stats["raw", g]["n"]
        for pol in ("raw", "repair"):
            c = stats[pol, g]
            assert n == sum(c[x] for x in STATUSES)
            results.append(
                {
                    "model": info["model"],
                    "group": g,
                    "policy": pol,
                    **{
                        x: c[x]
                        for x in ("n", *STATUSES, "observed", "paid", "total", "asks", "replaced")
                    },
                    "accuracy": round(100 * c["correct"] / n, 4) if n else "",
                    "mean_total": round(c["total"] / n, 4) if n else "",
                }
            )
        diffs = [by_db[g, d]["diff"] for d in dbs]
        counts = [by_db[g, d]["n"] for d in dbs]
        assert (
            sum(counts) == n
            and sum(diffs) == stats["repair", g]["correct"] - stats["raw", g]["correct"]
        )
        vals = [
            100 * sum(diffs[i] for i in ids) / size
            for ids in boot
            if (size := sum(counts[i] for i in ids))
        ]
        cut = statistics.quantiles(vals, n=40, method="inclusive") if len(vals) > 1 else []
        paired.append(
            {
                "model": info["model"],
                "group": g,
                "n": n,
                "diff": sum(diffs),
                "delta_pp": round(100 * sum(diffs) / n, 4) if n else "",
                "lo": round(cut[0], 4) if cut else "",
                "hi": round(cut[-1], 4) if cut else "",
                "wins": sum(x > 0 for x in diffs),
                "losses": sum(x < 0 for x in diffs),
                **{
                    x + "_to_" + y: transitions[g][x + "_to_" + y]
                    for x in STATUSES
                    for y in STATUSES
                },
            }
        )
    emit(out / "results.csv", results)
    emit(out / "paired.csv", paired)
    emit(
        out / "by_db.csv",
        [
            {"model": info["model"], "group": g, "db": db, "n": c["n"], "diff": c["diff"]}
            for (g, db), c in sorted(by_db.items())
        ],
    )
    meta = {
        "model": info["model"],
        "split": info["split"],
        "n": info["n"],
        "events": len(done) * 2,
        "files": {
            name: sha(source / name)
            for name in ("run.json", "events.jsonl.gz", "receipts.jsonl.gz")
        },
        "code": sha(Path(__file__)),
        "repair": info["code"]["repair.py"],
    }
    (out / "run.json").write_text(json.dumps(meta, indent=2, sort_keys=True) + "\n")
    print(info["model"], info["split"], len(done) * 2, "episodes")
    for r in paired:
        print(
            *(
                r[k]
                for k in ("group", "n", "diff", "delta_pp", "wrong_to_correct", "correct_to_wrong")
            )
        )


if __name__ == "__main__":
    args = argparse.ArgumentParser()
    args.add_argument("source", type=Path)
    args.add_argument("out", type=Path)
    p = args.parse_args()
    evaluate(p.source, p.out)
