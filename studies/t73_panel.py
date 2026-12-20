"""T7.3 v1.1 design only. Allocate review work from anonymous metadata, never outcomes."""

import json
from collections import Counter
from hashlib import sha256

from check_t73 import BASE, read, require

STATES = ["original", "single_change", "two_changes"]
ACCESS = ["limited", "totals", "detail"]


def allocate(groups, models):
    ledger = {}
    for env, data in sorted(groups.items()):
        controls = []
        for group, part in sorted(data["groups"].items()):
            ids = sorted(part["members"])
            require(
                ids and sha256(json.dumps(ids).encode()).hexdigest() == group,
                "group ID",
            )
            require(
                len(set(ids)) == len(ids) and ledger.keys().isdisjoint(ids),
                "reused model",
            )
            require(
                all(i in models and models[i]["environment"] == env for i in ids),
                "bad environment",
            )
            priority = [i for i in ids if models[i]["relational_screen"]]
            require(len(priority) == part["screened"], "screen mismatch")
            if not priority:
                controls.extend(ids)
            for model in ids:
                ledger[model] = {
                    "environment": env,
                    "component": group,
                    "replay": models[model]["modes"],
                    "pending_source_overlap": models[model][
                        "pending_shared_source_review"
                    ],
                    "review": "pending",
                    "panel": "structural" if model in priority else "audit",
                    "native_states": STATES if model in priority else [],
                    "followup_on_single": ACCESS
                    if priority and priority[0] == model
                    else [],
                }
        if controls:
            ledger[min(controls)].update(
                panel="simple_control", native_states=[STATES[0]]
            )
    require(ledger.keys() == models.keys(), "missing model")
    return ledger


def summarize(rows):
    primary = [row for row in rows if row["panel"] == "structural"]
    n = sum(len(r["native_states"]) for r in rows)
    q = sum(len(r["followup_on_single"]) for r in rows)
    return {
        "review_models": len(rows),
        "structural_models": len(primary),
        "structural_components": len({r["component"] for r in primary}),
        "simple_controls": sum(r["panel"] == "simple_control" for r in rows),
        "native_condition_cap": n,
        "followup_condition_cap": q,
        "total_condition_cap": n + q,
    }


def report():
    meta, structure = read(BASE / "checks.json"), read(BASE / "structure.json")
    require(
        meta["sha256"]["candidates"]
        == structure["candidates_sha256"]
        == sha256((BASE / "candidates.json").read_bytes()).hexdigest(),
        "roster drift",
    )
    models = read(BASE / "candidates.json")["models"]
    groups = structure["environments"]
    rows = allocate(groups, models)
    by_env = {
        e: summarize([r for r in rows.values() if r["environment"] == e])
        for e in groups
    }
    totals = summarize(list(rows.values()))
    require(
        totals == dict(sum((Counter(x) for x in by_env.values()), Counter())),
        "environment overlap",
    )
    require(
        totals["followup_condition_cap"]
        == totals["structural_components"] * len(ACCESS),
        "unbalanced access",
    )
    return {
        "version": "T7.3-v1.1",
        "status": "review_all_61_no_new_tasks_admitted",
        "scope": "Public controlled supplement only. Never append to the original external cohort.",
        "verified_business_pipelines": None,
        "verified_independent_projects": None,
        "admitted_tasks": 0,
        "episodes_run": 0,
        "structure_sha256": sha256((BASE / "structure.json").read_bytes()).hexdigest(),
        "totals": totals,
        "by_environment": by_env,
        "models": rows,
    }


if __name__ == "__main__":
    print(json.dumps(report(), sort_keys=True, indent=2))
