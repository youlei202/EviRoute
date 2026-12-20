"""T8.9.3b CPU development timing. Each invocation is one single-thread process."""

import json
import random
import sys
from hashlib import sha256
from pathlib import Path
from statistics import median
from time import perf_counter_ns

from t73_catalog import emit, require
from t893b import PLANS
from t893b_inputs import ALL, OUT, check_types, dataset

SEEDS = (11, 23, 47)
ROUNDS = 15


def fingerprint():
    modules = ["t893b", "t893b_inputs", "t893b_beans", "t893b_check", "t893b_run"]
    paths = [Path(__file__).with_name(n + ".py") for n in modules] + [
        OUT / "checks.json",
        OUT / "design.sha256",
    ]
    return {p.name: sha256(p.read_bytes()).hexdigest() for p in paths}


def run(seed):
    require(seed in SEEDS, "seed")
    rng = random.Random(seed)
    expected = json.loads((OUT / "checks.json").read_bytes())
    records = {}
    for kind in ALL:
        with dataset(kind) as (db, tasks, info):
            for key, task in tasks.items():
                expected_case = expected[key]
                require(
                    sha256(task.text.encode()).hexdigest()
                    == expected_case["request_sha256"],
                    "different request",
                )
                batches = []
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
                    batches.append(readings)
                records[key] = {"setup": info, "batches_ns": batches}
    return {"seed": seed, "recipe": fingerprint(), "records": records}


def ms(x):
    return round(x / 1e6, 6)


def summary():
    rows = {}
    checks = json.loads((OUT / "checks.json").read_bytes())
    keys = {k for k, v in checks.items() if not v["controlled_input_change"]}
    require(len(keys) == 9, "changed cases")
    for seed in SEEDS:
        data = json.loads((OUT / f"run_{seed}.json").read_bytes())
        require(
            data["recipe"] == fingerprint()
            and data["seed"] == seed
            and set(data["records"]) == keys,
            "run drift",
        )
        for k, rec in data["records"].items():
            trials = rec["batches_ns"]
            require(
                len(trials) == 2 + ROUNDS
                and all(
                    len(v) == len(PLANS)
                    and set(dict(v)) == set(PLANS)
                    and all(type(t) == int and t > 0 for _, t in v)
                    for v in trials
                ),
                "timing missing",
            )
            times = {p: ms(median(dict(b)[p] for b in trials[2:])) for p in PLANS}
            first = {p: ms(dict(trials[0])[p]) for p in PLANS}
            rows.setdefault(k, []).append(
                {"ms": times, "first_ms": first, "cert": ms(rec["setup"]["cert_ns"])}
            )
    cases = {}
    for k, logs in rows.items():
        cases[k] = {
            "median_ms": {p: median(r["ms"][p] for r in logs) for p in PLANS},
            "with_cert_ms": {
                p: round(median(r["cert"] + r["ms"][p] for r in logs), 6) for p in PLANS
            },
            "group_wins_vs_row": sum(r["ms"]["group"] < r["ms"]["row"] for r in logs),
            "process": logs,
        }
    panels = {}
    for kind, subset in [
        (s, [k for k in sorted(keys) if k.startswith(s + ".")]) for s in ALL
    ] + [
        ("original_five", [k for k in sorted(keys) if not k.startswith("beans.")]),
        ("all", sorted(keys)),
    ]:
        panels[kind] = {
            f: {p: round(sum(cases[k][f][p] for k in subset), 6) for p in PLANS}
            for f in ("median_ms", "with_cert_ms")
        }
        panels[kind]["by_process"] = [
            {
                p: round(sum(cases[k]["process"][i]["ms"][p] for k in subset), 6)
                for p in PLANS
            }
            for i in range(len(SEEDS))
        ]
    return {"seeds": SEEDS, "rounds": ROUNDS, "cases": cases, "panels": panels}


if __name__ == "__main__":
    emit(run(int(sys.argv[1])) if len(sys.argv) > 1 else summary())
