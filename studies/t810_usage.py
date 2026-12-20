"""Reconcile archived operations, actual SQL and answers. No model or SQL invocation."""

import json
from collections import Counter
from hashlib import sha256
from pathlib import Path
from zipfile import ZipFile

from t73_catalog import emit, require
from t893b import PLANS as OLD_PLANS
from t893b_inputs import OUT

ROOT = OUT.parent


def check_trial(trial, case):
    plan = {"C": "row", "D": "group"}[trial["arm"]]
    labels = sorted(
        case["receipt"], key=lambda k: 0 if k == "current" else int(k.split(":")[0])
    )
    expected = [[i, *case["receipt"][k]["after"]] for i, k in enumerate(labels)]
    runs = rejected = 0
    for step in trial["steps"]:
        if "explore" not in (step["action"] or {}):
            continue
        host, reply = step["host"], step["reply"]
        if step["meter"]["evidence"] == 0:
            require(
                not host
                and reply
                == {
                    "error": "expected the visible target and roster contract",
                    "ok": False,
                },
                "unexplained rejection",
            )
            rejected += 1
            continue
        require(
            step["meter"]["evidence"] == 1
            and host["plan"] == plan
            and sha256(host["sql"].encode()).hexdigest() == case["sql_sha256"][plan]
            and host["labels"] == labels
            and reply["ok"]
            and not reply["truncated"]
            and reply["rows"] == expected,
            "archived query or evidence mismatch",
        )
        runs += 1
    return runs, rejected


def trials(folder, checks, expected_arms):
    panel = {}
    for path in sorted(folder.glob("*-[CD].json")):
        trial = json.loads(path.read_bytes())
        key = trial["case"].removeprefix("fixed.")
        group = trial["profile"] + "/" + trial["arm"]
        cases = panel.setdefault(group, {})
        require(key not in cases, "duplicate trial")
        cases[key] = check_trial(trial, checks["states"][key])
    require(set(panel) == set(expected_arms), "missing arm")
    out = {}
    for group, cases in panel.items():
        require(set(cases) == set(checks["panels"]["main"]["states"]), "missing trial")
        out[group] = {
            "trials": len(cases),
            "ran": sum(r > 0 for r, _ in cases.values()),
            "successful_queries": sum(r for r, _ in cases.values()),
            "rejected_requests": sum(f for _, f in cases.values()),
            "no_execution": [k for k, (r, _) in cases.items() if r == 0],
        }
    return out


def timing(checks):
    code = sha256(Path(__file__).with_name("t893b.py").read_bytes()).hexdigest()
    result = {"plans": OLD_PLANS}
    with ZipFile(OUT / "initial_record.zip") as archive:
        for series in ("initial", "repeat"):
            batches = Counter()
            for stem, panel in (("run", "main"), ("sensitivity", "sensitivity")):
                for seed in (11, 23, 47):
                    name = f"{stem}_{seed}.json"
                    data = json.loads(
                        archive.read("results/studies/t893b/" + name)
                        if series == "initial"
                        else (OUT / name).read_bytes()
                    )
                    require(
                        data["seed"] == seed and data["recipe"]["t893b.py"] == code,
                        "unmatched timing code",
                    )
                    require(
                        set(data["records"]) == set(checks["panels"][panel]["states"]),
                        "timing panel drift",
                    )
                    for rec in data["records"].values():
                        require(len(rec["batches_ns"]) == 17, "incomplete repetitions")
                        for batch in rec["batches_ns"]:
                            require(
                                sorted(p for p, _ in batch) == sorted(OLD_PLANS)
                                and all(t > 0 for _, t in batch),
                                "changed historical plans",
                            )
                            batches[panel] += 1
            result[series] = dict(batches)
    return result


def report():
    checks = json.loads((ROOT / "t810/checks.json").read_bytes())
    legacy = {}
    for path in sorted((ROOT / "t893_given/trials").glob("*/*.json")):
        last = json.loads(path.read_bytes())["pair"]["C"]["trace"][-1]
        require(last["reply"]["ok"], "failed legacy call")
        legacy[str(path.relative_to(ROOT / "t893_given/trials"))] = last["tag"]
    require(len(legacy) == 12, "legacy coverage")
    # Both unchanged versions were already resolved by source, although SQL ran.
    selected = Counter(
        v for k, v in legacy.items() if not k.endswith("/unchanged.json")
    )
    return {
        "given_v1": {"all_calls": legacy, "needs_database": dict(selected)},
        "timing": timing(checks),
        "main": trials(
            ROOT / "t893c/trials", checks, ["q36/C", "q36/D", "oss/C", "oss/D"]
        ),
        "supplement": trials(ROOT / "t893c/fixed/trials", checks, ["oss/C"]),
    }


if __name__ == "__main__":
    emit(report())
