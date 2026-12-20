"""Extra checks, always separate from the registered primary outcomes."""

from hashlib import sha256
from itertools import product

import t893c as run
from t73_catalog import emit, require
from t73_replay import quote
from t893b_check import independent
from t893b_inputs import dataset
from t893c_method import run as candidate
from t893c_review import inventory, read
from t893c_score import _covered, _target, score
from t893c_semantics import _SNAPSHOTS, _change, audit


def method_check():
    result = {}
    for kind, name in product(run.ALL, _SNAPSHOTS):
        with dataset(kind) as (db, tasks, meta):
            if meta["published"]:
                db.execute("DROP TABLE " + quote(meta["published"]))
            n = _change(db, kind, next(iter(tasks.values())), name)
            for case, t in tasks.items():
                pairs = [x["after"] for x in independent(db, t, n)]
                db.execute("DROP TABLE ref_ledger")
                ref = [[i, *pair] for i, pair in enumerate(pairs)]
                plans = {}
                for arm in "CD":
                    reply = candidate(db, t.text, t.roster, t.keys, arm)
                    plans[arm] = {
                        "correct": reply["rows"] == ref,
                        "sql_hash": sha256(reply["sql"].encode()).hexdigest(),
                    }
                result.setdefault(case, {})[name] = {
                    "n": n,
                    "expected": ref,
                    "plans": plans,
                }
    return result


def packet(tr, info):
    calls = [
        {"id": s["id"], "sql": s["action"]["sql"], "reply": s["reply"]}
        for s in tr["steps"]
        if "id" in s
    ]
    last = tr["steps"][-1]["action"] or {}
    return {
        "info": info,
        "calls": calls,
        "cited": last.get("submit", {}).get("citations", []),
    }


def review_packets(records, truth):
    result = {}
    for kind in run.ALL:
        with run.snapshot(kind) as (db, tasks, _):
            for slot, r in records.items():
                if r["arm"] not in "AB" or r["case"] not in tasks:
                    continue
                calls = [s for s in r["steps"] if s.get("reply", {}).get("ok")]
                if calls and not score(r, truth[r["case"]])["F"]:
                    data = packet(r, run.public(db, tasks[r["case"]]))
                    result[slot] = {"id": run.digest(data)[:12], "data": data}
    return result


def sensitivity():
    records = inventory()
    truth = read(run.PREV / "checks.json")
    inputs = {c: {} for c in run.CASES}
    for slot, r in records.items():
        if r["arm"] in "AB":
            for st in r["steps"]:
                if "id" in st and st["reply"]["ok"]:
                    inputs[r["case"]][slot + "-" + str(st["id"])] = st["action"]["sql"]
    checks = audit(inputs)
    derived = method_check()
    rows = {}
    for slot, r in records.items():
        case = r["case"]
        arm = r["arm"]
        ref = truth[case]
        target = _target(ref)[0]
        evidence = {}
        actual = 0
        for st in r["steps"]:
            if "id" not in st or not st["reply"]["ok"]:
                continue
            actual += 1
            i = st["id"]
            ids = _covered(st["reply"], target)
            if not ids:
                continue
            if arm in "AB":
                chk = checks[case][slot + "-" + str(i)]
                ok = ids <= set(chk["covered"])
            else:
                versions = [x["plans"][arm] for x in derived[case].values()]
                require(
                    all(
                        x["sql_hash"] == sha256(st["host"]["sql"].encode()).hexdigest()
                        for x in versions
                    ),
                    "SQL changed",
                )
                ok = all(x["correct"] for x in versions)
            if ok:
                evidence[i] = ids
        primary = score(r, ref)
        last = r["steps"][-1]["action"] or {}
        citations = last.get("submit", {}).get("citations", [])
        rows[slot] = {
            "F_confirmed": set().union(*evidence.values()) == set(target),
            "Y_confirmed": primary["Y"] and all(i in evidence for i in citations),
            "successful_calls": actual,
            "no_attempt": not any("id" in st for st in r["steps"]),
            "no_success": actual == 0,
            "ever_error": any(
                "id" in st and not st["reply"]["ok"] for st in r["steps"]
            ),
            "upper_F": actual > 0,
            "upper_Y": bool(actual and primary["decision_ok"] and primary["valid_ok"]),
        }
    summary = {}
    for p, a in product(run._ENDPOINTS, run.ARMS):
        block = [rows[f"{p}-{case}-{a}"] for case in run.CASES]
        summary[p + "-" + a] = {k: sum(row[k] for row in block) for k in block[0]}
    return {
        "summary": summary,
        "rows": rows,
        "program": derived,
        "sql": checks,
        "equivalent_review": {
            k: v["id"] for k, v in review_packets(records, truth).items()
        },
    }


if __name__ == "__main__":
    emit(sensitivity())
