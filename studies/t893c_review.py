"""Offline T8.9.3c replay. Recreate every prompt hash, tool observation and score."""

import json
import sys
from hashlib import sha256
from itertools import product

import t893c as run
from t73_catalog import emit, require
from t893c_score import score

METRICS = (
    "first",
    "by_read_one",
    "by_read_two",
    "F",
    "decision_ok",
    "valid_ok",
    "citations_ok",
    "Y",
    "recovered",
    "unused",
    "turns",
    "tools",
    "errors",
    "truncated",
    "paid",
    "metadata",
    "certification",
    "prompt",
    "generated",
)


def read(path):
    return json.loads(path.read_bytes())


def inventory():
    root = run.OUT / "trials"
    expected = {
        f"{p}-{case}-{arm}"
        for p, case, arm in product(run._ENDPOINTS, run.CASES, run.ARMS)
    }
    actual = {r.stem for r in root.glob("*.json")}
    require(expected == actual, "incomplete or unexpected positions")
    records = {k: read(root / (k + ".json")) for k in sorted(actual)}
    for k, r in records.items():
        require(
            k == r["slot"] == f"{r['profile']}-{r['case']}-{r['arm']}", "mixed position"
        )
    return records


def verify(db, task, r, reg, count):
    replies = iter(r["steps"])

    def recorded(msg):
        step = next(replies)
        entry = step["model"]
        limit = min(msg["body"]["max_tokens"], 65536 - entry["count"])
        require(entry["limit"] == limit and 0 < entry["count"] < 65536, "invalid limit")
        require(
            entry["finish"] == "stop" or entry["content"] is None, "unsafe response"
        )
        return entry

    new = run.trial(db, task, r["case"], r["arm"], r["profile"], recorded, count, reg)
    require(next(replies, None) is None, "spurious turns")
    require(set(r) == set(new) | {"setup"}, "unexpected trace format")
    for k in ("cert_ns", "load_ns"):
        require(r["setup"][k] > 0, "unmetered common setup")
    for st, old in zip(new["steps"], r["steps"], strict=True):
        if "db_ns" in st:
            require(old["db_ns"] > 0, "unmetered tool")
            st["db_ns"] = old["db_ns"]
    require(
        run.digest(new) == run.digest({k: r[k] for k in new}),
        "offline replay differs " + r["slot"],
    )


def truth_for(t, truth):
    require(
        sha256(t.text.encode()).hexdigest() == truth["request_sha256"]
        and not truth["controlled_input_change"],
        "wrong task",
    )


def metrics(trace, truth):
    result = score(trace, truth)
    steps = trace["steps"]
    calls = [s for s in steps if "id" in s]
    until = result["first_at"]
    reads = sum(s["paid"] for s in calls[:until]) if until else None
    result.update(
        by_read_one=reads == 1,
        by_read_two=reads is not None and reads <= 2,
        first_at_read=reads,
        turns=len(steps),
        tools=len(calls),
        errors=sum(not s["reply"]["ok"] for s in calls),
        unused=not calls,
        recovered=bool(until and until > 1),
        truncated=sum(s["model"]["finish"] == "length" for s in steps),
        metadata=sum(s["meter"]["metadata"] for s in calls),
        certification=sum(s["meter"]["certification"] for s in calls),
        paid=trace["paid"],
        generated=trace["generated"],
        prompt=sum(s["model"]["usage"]["prompt_tokens"] for s in steps),
    )
    if not result["F"]:
        failure = "no_tool" if not calls else "no_complete_evidence"
    elif not result["submitted"]:
        failure = "no_submit"
    elif not result["decision_ok"] or not result["valid_ok"]:
        failure = "decision_or_set"
    elif not result["citations_ok"]:
        failure = "citation"
    else:
        failure = None
    result["failure"] = failure
    return result


def totals(rows):
    return {"positions": len(rows), **{k: sum(r[k] for r in rows) for k in METRICS}}


def compare(p, rows, left, right):
    a = {case: rows[f"{p}-{case}-{left}"] for case in run.CASES}
    b = {case: rows[f"{p}-{case}-{right}"] for case in run.CASES}
    out = {}
    for key in ("first", "by_read_two", "F", "Y"):
        out[key] = {
            label: [c for c in run.CASES if (a[c][key], b[c][key]) == pair]
            for label, pair in [
                ("left_only", (True, False)),
                ("right_only", (False, True)),
                ("both", (True, True)),
                ("neither", (False, False)),
            ]
        }
    for l, x, y in (("left", a, b), ("right", b, a)):
        out[l + "_Y_with_exclusive_F"] = [
            c for c in run.CASES if x[c]["Y"] and not y[c]["F"]
        ]
        out[l + "_Y_both_have_F"] = [
            c for c in run.CASES if x[c]["Y"] and y[c]["F"] and not y[c]["Y"]
        ]
    return out


def summarize(records, truth):
    rows = {k: metrics(r, truth[r["case"]]) for k, r in records.items()}
    masks = {
        "all": run.CASES,
        **{
            kind: [case for case in run.CASES if case.startswith(kind + ".")]
            for kind in run.ALL
        },
        "current_fails": [
            case
            for case in run.CASES
            if truth[case]["receipt"]["current"]["after"] != [0, 0]
        ],
    }
    by_group = {
        name: {
            p: {
                a: totals([rows[f"{p}-{case}-{a}"] for case in cases]) for a in run.ARMS
            }
            for p in run._ENDPOINTS
        }
        for name, cases in masks.items()
    }
    return {
        "by_group": by_group,
        "compared": {
            p: {a + b: compare(p, rows, a, b) for a, b in ("BC", "AC", "CD")}
            for p in run._ENDPOINTS
        },
        "positions": rows,
    }


def replay():
    records = inventory()
    reg = run.register()
    count = run.setup()
    truth = read(run.PREV / "checks.json")
    for kind in run.ALL:
        with run.snapshot(kind) as (db, tasks, _):
            for case, t in tasks.items():
                truth_for(t, truth[case])
                for p, a in product(run._ENDPOINTS, run.ARMS):
                    verify(db, t, records[f"{p}-{case}-{a}"], reg, count)
    return summarize(records, truth)


if __name__ == "__main__":
    if sys.argv[1:]:
        raise SystemExit("no options")
    emit(replay())
