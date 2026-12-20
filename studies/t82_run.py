"""Offline experiment runner. Validation, profiling and timing run separately."""

import argparse
import gzip
import hashlib
import json
import os
import random
import sys
from itertools import product
from pathlib import Path
from statistics import median
from time import perf_counter_ns as now

import duckdb
import sqlglot
import t82_fixture as fixture
from t73_catalog import emit, require
from t82 import ACCESS, PLANS, SIDES, Request, Session, Snapshot
from t82_summary import SEEDS, summarize

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "results/studies/t82"
SIZES = (1024, 16384)
STATES = ("near", "far", "clean")
BATCHES = tuple(product(SIZES, SIDES, STATES, ACCESS))
QUESTIONS = (("x", "release"), ("y", "release"), ("x", "audit"))
LENGTHS = (1, 3)


def identity(batch, length):
    return "-".join(map(str, (*batch, length)))


def connection():
    return duckdb.connect(config={"threads": 1, "enable_external_access": "false"})


def inputs(db, batch):
    access = batch[-1]
    start = now()
    fixture.install(db, *batch)
    # Coarse, shared catalog sizes, never fine enough to encode a one-row fault.
    stats = dict(
        db.execute("""SELECT table_name,estimated_size FROM duckdb_tables()
                            WHERE table_name in ('x','y')""").fetchall()
    )
    sizes = tuple(round(stats[s] / 1024) * 1024 for s in SIDES)
    # Opaque version for this immutable snapshot, never used for plan selection.
    version = hashlib.sha256(repr(batch).encode()).hexdigest()
    meta = Snapshot(
        version, access, sizes, version, version if access == "ready" else None
    )
    return meta, now() - start


def evaluator(batch):
    gold = fixture.oracle(*batch[:3])
    target = {
        s: (
            sum(c == 0 for c in counts.values()),
            sum(max(0, c - 1) for c in counts.values()),
        )
        for s, counts in gold.items()
    }

    def validate(req, a):
        s = req.change
        if a.witness is None:
            require(target[s] == (0, 0), "false approval")
        else:
            require(a.witness in gold[s] and gold[s][a.witness] != 1, "invalid witness")
        if a.missing is not None:
            require((a.missing, a.extra) == target[s], "bad summary")
        elif req.goal == "audit":
            raise ValueError("missing totals")

    return validate


def scan_counts(node):
    # EXPLAIN ANALYZE's top-level cumulative_rows_scanned may be zero.
    reads = {}
    if node.get("operator_type") == "TABLE_SCAN":
        table = node["extra_info"]["Table"]
        reads[table] = node["operator_rows_scanned"]
    for child in node.get("children", []):
        for k, v in scan_counts(child).items():
            reads[k] = reads.get(k, 0) + v
    return reads


def episode(db, meta, plan, length, validate, profile=False):
    path = []
    answers = []
    times = []

    def execute(tag, sql):
        rows = db.execute(sql).fetchall()
        item = {"op": tag, "rows": len(rows)}
        if profile:
            info = json.loads(
                db.execute("EXPLAIN (ANALYZE, FORMAT JSON) " + sql).fetchone()[1]
            )
            item["scanned"] = scan_counts(info)
            require(item["scanned"], "missing profile counters")
            item["sql"] = sql
        path.append(item)
        return rows

    session = None
    for change, goal in QUESTIONS[:length]:
        request = Request(meta.version, change, goal)
        start = now()
        if session is None:
            session = Session(plan, meta, execute)
        answer = session.ask(request)
        delivered = (answer.witness, answer.missing, answer.extra)
        times.append(now() - start)
        # Hidden values are only consulted by the grader, outside delivery time.
        validate(request, answer)
        answers.append(delivered)
    require(len(path) <= 8, "over budget")
    return times, path, answers


def verify():
    traces = []
    for batch in BATCHES:
        with connection() as db:
            meta, _ = inputs(db, batch)
            fixture.verify(db, *batch)
            validate = evaluator(batch)
            for plan in PLANS:
                first = None
                for length in LENGTHS:
                    _, path, answers = episode(
                        db, meta, plan, length, validate, profile=True
                    )
                    if first is not None:
                        p, a = first
                        require(
                            p == path[: len(p)] and a == answers[:1],
                            "future-dependent prefix",
                        )
                    first = path, answers
                    traces.append(
                        {
                            "seq": identity(batch, length),
                            "plan": plan,
                            "version": meta.version,
                            "sizes": meta.sizes,
                            "path": path,
                            "answers": answers,
                        }
                    )
    return traces


def worker(seed):
    require(seed in SEEDS, "unknown seed")
    rng = random.Random(seed)
    batches = list(BATCHES)
    rng.shuffle(batches)
    # All three processes start on the same problem for comparable cold calls.
    batches.remove(BATCHES[0])
    batches.insert(0, BATCHES[0])
    rows = []
    installs = {}
    start = now()
    for batch in batches:
        validate = evaluator(batch)
        with connection() as db:
            meta, cost = inputs(db, batch)
            installs[identity(batch, 0)] = cost
            for rep in range(-1, 16):
                lengths = list(LENGTHS)
                rng.shuffle(lengths)
                for length in lengths:
                    plans = list(PLANS)
                    rng.shuffle(plans)
                    for plan in plans:
                        r = {
                            "seq": identity(batch, length),
                            "seed": seed,
                            "rep": rep,
                            "access": batch[-1],
                            "plan": plan,
                        }
                        try:
                            t, path, answers = episode(db, meta, plan, length, validate)
                            r.update(
                                ns=t,
                                ops=[v["op"] for v in path],
                                rows=sum(v["rows"] for v in path),
                                answers=answers,
                                ok=True,
                            )
                        except (
                            duckdb.Error,
                            ValueError,
                            ArithmeticError,
                            RuntimeError,
                        ) as e:
                            r.update(ok=False, error=repr(e))
                        rows.append(r)
    return {
        "seed": seed,
        "pid": os.getpid(),
        "python": sys.version.split()[0],
        "duckdb": duckdb.__version__,
        "sqlglot": sqlglot.__version__,
        "threads": 1,
        "elapsed_ns": now() - start,
        "install_ns": installs,
        "records": rows,
    }


def workload(files, traces):
    rows = [r for f in files for r in f["records"]]
    require([f["seed"] for f in files] == list(SEEDS), "seed manifest")
    inventory = {identity(b, k): (b, k) for b, k in product(BATCHES, LENGTHS)}
    require({r["seq"] for r in rows} == set(inventory), "missing sequence")
    index = {(t["seq"], t["plan"]): t for t in traces}
    require(len(index) == len(traces) == len(inventory) * len(PLANS), "missing profile")
    for r in rows:
        b, k = inventory[r["seq"]]
        require(
            r["ok"] and len(r["ns"]) == k and r["access"] == b[-1], "failed sequence"
        )
        t = index[r["seq"], r["plan"]]
        require(
            r["ops"] == [v["op"] for v in t["path"]]
            and r["rows"] == sum(v["rows"] for v in t["path"])
            and r["answers"] == t["answers"],
            "inconsistent execution",
        )
    result = summarize(rows, PLANS)
    result["installed_ms"] = {
        str(f["seed"]): sum(f["install_ns"].values()) / 1e6 for f in files
    }
    result["install_median_ms"] = {
        a: median(
            v for f in files for k, v in f["install_ns"].items() if k.split("-")[3] == a
        )
        / 1e6
        for a in ACCESS
    }
    result["metrics"] = {}
    for p in PLANS:
        calls = [op for t in traces if t["plan"] == p for op in t["path"]]
        result["metrics"][p] = {
            "calls": len(calls),
            "result_rows": sum(c["rows"] for c in calls),
            "scan_rows": sum(sum(c["scanned"].values()) for c in calls),
            "storage_bytes": None,
        }
    groups = {}
    for dim, i in (("n", 0), ("heavy", 1), ("state", 2), ("length", 4)):
        labels = {key: ((*b, n)[i]) for key, (b, n) in inventory.items()}
        for v in sorted(set(labels.values())):
            s = summarize([r for r in rows if labels[r["seq"]] == v], PLANS)
            groups[f"{dim}={v}"] = {
                k: s[k]
                for k in (
                    "sequences",
                    "totals_ms",
                    "fastest_fixed",
                    "online_vs",
                    "prefix_ms",
                )
            }
    result["subgroups"] = groups
    return result


def read(path):
    with gzip.open(path, "rt") as f:
        return json.load(f)


def save(path, value):
    with gzip.open(path, "xt", compresslevel=6) as f:
        json.dump(value, f, separators=(",", ":"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("verify", "time", "summary"))
    parser.add_argument("--seed", type=int, choices=SEEDS)
    parser.add_argument("--out", type=Path, default=OUT)
    args = parser.parse_args()
    require(
        duckdb.__version__ == "1.4.3" and sqlglot.__version__ == "30.40.0",
        "wrong versions",
    )
    out = args.out
    out.mkdir(exist_ok=True, parents=True)
    if args.action == "verify":
        save(out / "profiles.json.gz", verify())
    elif args.action == "time":
        require(args.seed in SEEDS, "specify --seed")
        rows = worker(args.seed)
        save(out / f"run_{args.seed}.json.gz", rows)
        require(all(r["ok"] for r in rows["records"]), "failed run")
    else:
        emit(
            workload(
                [read(out / f"run_{s}.json.gz") for s in SEEDS],
                read(out / "profiles.json.gz"),
            )
        )


if __name__ == "__main__":
    main()
