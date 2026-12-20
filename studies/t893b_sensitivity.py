"""Post-hoc sensitivity only. Reuse the unmodified timing loop on the fixed input changes."""

import json
import random
import sys
from hashlib import sha256
from statistics import median
from time import perf_counter_ns

from t73_catalog import emit, require
from t893b import PLANS
from t893b_inputs import OUT, WAREHOUSE, check_types, dataset, perturbed
from t893b_run import ROUNDS, SEEDS, fingerprint, ms


def source():
    p = OUT.parents[2] / "studies"
    return {
        **fingerprint(),
        **{
            s: sha256((p / s).read_bytes()).hexdigest()
            for s in ("t893b_sensitivity.md", "t893b_sensitivity.py")
        },
    }


def run(seed):
    require(seed in SEEDS, "seed")
    rng = random.Random(seed)
    expected = json.loads((OUT / "checks.json").read_bytes())
    reports = {}
    for kind in WAREHOUSE:
        with dataset(kind) as (db, tasks, info):
            base = next(iter(tasks.values()))
            for name, task in perturbed(db, base):
                key = kind + "." + name
                expected_case = expected[key]
                require(
                    expected_case["controlled_input_change"]
                    and sha256(task.text.encode()).hexdigest()
                    == expected_case["request_sha256"],
                    "wrong input",
                )
                logs = []
                for iteration in range(-2, ROUNDS):
                    order = list(PLANS)
                    rng.shuffle(order)
                    readings = []
                    for plan in order:
                        begin = perf_counter_ns()
                        a = task.compile()
                        if plan != "replay":
                            check_types(db, a)
                        receipt = a.execute(db, plan, info["n"])
                        encoded = json.dumps(
                            receipt, sort_keys=True, separators=(",", ":")
                        )
                        elapsed = perf_counter_ns() - begin
                        require(
                            len(encoded) > 0 and receipt == expected_case["receipt"],
                            "wrong receipt",
                        )
                        readings.append([plan, elapsed])
                    logs.append(readings)
                reports[key] = {"setup": info, "batches_ns": logs}
    return {"seed": seed, "recipe": source(), "records": reports}


def summary():
    expected = json.loads((OUT / "checks.json").read_bytes())
    keys = [k for k, r in expected.items() if r["controlled_input_change"]]
    require(len(keys) == 14, "coverage drift")
    logs = []
    for seed in SEEDS:
        run = json.loads((OUT / f"sensitivity_{seed}.json").read_bytes())
        require(
            run["seed"] == seed
            and run["recipe"] == source()
            and set(run["records"]) == set(keys),
            "run drift",
        )
        logs.append(run["records"])
    cases = {}
    for k in keys:
        cases[k] = {}
        for add, label in ((False, "median_ms"), (True, "with_cert_ms")):
            by_process = []
            for log in logs:
                batches = log[k]["batches_ns"]
                require(
                    len(batches) == ROUNDS + 2
                    and all(
                        len(b) == len(PLANS) and set(dict(b)) == set(PLANS)
                        for b in batches
                    ),
                    "missing plan",
                )
                cert = log[k]["setup"]["cert_ns"] if add else 0
                by_process.append(
                    {
                        p: ms(cert + median([dict(b)[p] for b in batches[2:]]))
                        for p in PLANS
                    }
                )
            cases[k][label] = {p: median([r[p] for r in by_process]) for p in PLANS}
            if add:
                cases[k]["group_wins_vs_row"] = sum(
                    r["group"] < r["row"] for r in by_process
                )
    panels = {
        kind: {
            m: {
                p: round(
                    sum(v[m][p] for k, v in cases.items() if k.startswith(kind + ".")),
                    6,
                )
                for p in PLANS
            }
            for m in ("median_ms", "with_cert_ms")
        }
        for kind in WAREHOUSE
    }
    return {"post_hoc": True, "cases": cases, "panels": panels}


if __name__ == "__main__":
    emit(run(int(sys.argv[1])) if len(sys.argv) > 1 else summary())
