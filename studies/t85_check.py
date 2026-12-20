"""CPU protocol checks only. Offline scripts are not evidence of model quality."""

from contextlib import contextmanager
from itertools import product

import t81
import t82
import t82_run
from pairing_preflight import ARMS
from step4_readonly import encode
from t6_freeze_access import Book, require, validate_events, wire_digest
from t6_freeze_values import ReadOnly
from t73_catalog import emit
from t83 import Trial
from t83_audit import CACHE, TASKS
from t83_dev import Script, check, counters, trial, verify_trace
from t85 import VERSION, Investigation
from t85_layers import fixed_pair, fixed_requests

FINISH = {"submit": {"receipt": 1}}
COMPARE = {
    "check": {
        "report": "a/report",
        "proposal": "b/report",
        "goal": "compare",
        "roster": None,
    }
}
GAP = {"submit": {"gap": "Missing complete evidence for the selected request."}}
# A duplicate NULL projection on key 1, no x for 2, no y for 3.
EDITS = {
    "unchanged": ("INNER", "INNER", 0),
    "single": ("LEFT", "INNER", 1),
    "double": ("LEFT", "LEFT", 2),
}


def fixture(mode):
    x, y, _ = EDITS[mode]
    files = {}
    for version, left, right in (("a", "INNER", "INNER"), ("b", x, y)):
        files[version + "/items.sql"] = (
            f"SELECT p.k,x.v FROM p {left} JOIN x ON x.k=p.k"
        )
        files[version + "/report.sql"] = (
            f"WITH t AS (SELECT k,v FROM items) SELECT t.k,t.v FROM t {right} JOIN y ON y.k=t.k"
        )
    return files


@contextmanager
def version_trial(arm, counts, mode="double", full=False, override=None):
    files = fixture(mode) if override is None else override
    packet = {
        "task": "Compare a/report.sql with b/report.sql. Report removed and added copies of complete rows.",
        "contract": "All files are SQL views scoped to their folder. Same snapshot, match columns by position including NULL and duplicates.",
        "version": wire_digest("synthetic-t85-v1" + encode(files)),
        "output_schemas": {
            folder + "/report": [["k", "INTEGER"], ["v", "INTEGER"]] for folder in "ab"
        },
    }
    if full:
        packet["files"] = files

    def setup(db):
        db.execute("CREATE TABLE p AS SELECT * FROM (VALUES (1),(2),(3)) t(k)")
        db.execute(
            "CREATE TABLE x AS SELECT * FROM (VALUES (1,NULL::INTEGER),(1,NULL),(3,4)) t(k,v)"
        )
        db.execute("CREATE TABLE y AS SELECT * FROM (VALUES (1),(2)) t(k)")
        packet["catalog"] = t81.catalog(db)

    def count(text):
        return max(c(text) for c in counts)

    with ReadOnly(setup, count) as db:
        yield Trial(arm, db, Book(files, counts), count, packet)


def scripted_sql(mode):
    x, y, _ = EDITS[mode]
    return {
        "sql": f"""WITH a AS (SELECT p.k,x.v FROM p JOIN x ON p.k=x.k JOIN y ON p.k=y.k),
       b AS (SELECT p.k,x.v FROM p {x} JOIN x ON p.k=x.k {y} JOIN y ON p.k=y.k)
       SELECT (SELECT count(*) FROM (SELECT * FROM a EXCEPT ALL SELECT * FROM b)),
              (SELECT count(*) FROM (SELECT * FROM b EXCEPT ALL SELECT * FROM a))"""
    }


def matrix(counts):
    import json

    logs = {}
    for mode, full in product(EDITS, (True, False)):
        expected = {"removed": 0, "added": EDITS[mode][2]}
        packet = None
        for arm in ARMS:
            with version_trial(arm, counts, mode, full) as t:
                packet = packet or t.public
                require(packet == t.public, "unequal arms")
                if arm in ("A", "B"):
                    reads = [] if full else [{"source": [i, 1]} for i in range(1, 5)]
                    end = {
                        "submit": {
                            "answer": "Protocol only",
                            "evidence": [len(reads) + 1],
                        }
                    }
                    cmds = [*reads, scripted_sql(mode), end]
                else:
                    cmds = [COMPARE, FINISH]
                row = Investigation(t).run(Script(cmds))
                verify_trace(row)
                require(
                    row["stop"] == "submitted"
                    and row["tools"]["sql"] == 1
                    and row["tools"]["source"] == (0 if full else 4),
                    "wrong accounting",
                )
                require(
                    row["trace"][-1]["reply"]["rows"] == [list(expected.values())],
                    "unexpected result",
                )
                if arm in ("C", "D"):
                    require(
                        json.loads(row["submit"]["answer"])["value"] == expected,
                        "wrong citation",
                    )
                logs[f"{mode}/{arm}/" + ("full" if full else "index")] = {
                    "packet": wire_digest(encode(packet)),
                    "source": row["tools"]["source"],
                    "sql": 1,
                    "counts": expected,
                }
    return logs


def pairs(counts):
    records = []
    for mode, full in product(EDITS, (True, False)):
        with (
            version_trial("B", counts, mode, full) as b,
            version_trial("C", counts, mode, full) as c,
        ):
            out = fixed_pair(b, c, Script([COMPARE, scripted_sql(mode)]), 11)
            for arm in ("B", "C"):
                data = out[arm]
                verify_trace(data)
                require(
                    data["counts"] == {"removed": 0, "added": EDITS[mode][2]},
                    "common verifier",
                )
                require(
                    data["stop"] == "observed" and data["tools"]["sql"] == 1,
                    "incomplete observation",
                )
                require(
                    data["trace"][-1]["reply"]["rows"] == [[0, EDITS[mode][2]]],
                    "wrong fixed evidence",
                )
            records.append(
                {
                    "mode": mode,
                    "full": full,
                    "common_pages": out["prefix_reads"],
                    "equivalent": True,
                }
            )
    return records


def plans(counts):
    records = []
    for state, access in product(t82_run.STATES, t82.ACCESS):
        batch = (1024, "x", state, access)
        validate = t82_run.evaluator(batch)
        for plan in t82.PLANS:
            with trial("D", counts, batch=batch, full=True) as t:
                steps = []
                for req, step in zip(
                    t82_run.QUESTIONS,
                    fixed_requests(t, plan, iter(t82_run.QUESTIONS)),
                    strict=True,
                ):
                    require(
                        step["stop"] == "observed", f"failed {plan}/{state}/{access}"
                    )
                    validate(t82.Request(t.cert.snapshot.version, *req), step["answer"])
                    steps.append(step["reads"])
                require(
                    sum(steps) == validate_events(t.access.events)["sql"],
                    "unbilled read",
                )
                records.append(
                    {"plan": plan, "state": state, "access": access, "reads": steps}
                )
    return records


def controls(counts):
    rows = []
    for name, args in TASKS.items():
        for arm in ("C", "D"):
            with trial(arm, counts, **args) as base:
                cmd = (
                    check(roster="expected_trips")
                    if name == "views"
                    else check("alt_x", "release")
                )
                row = Investigation(base).run(Script([cmd, FINISH]))
                verify_trace(row)
                result = row["observations"][0]["response"]
                require(
                    row["stop"] == "submitted" and result["ok"], "development protocol"
                )
                if name == "views":
                    require(
                        result["compliant"] == ["0:I>E"]
                        and result["sites"]["0"]["file"] == "priced.sql",
                        "wrong binding",
                    )
                else:
                    require(
                        result["value"] == {"allowed": False, "key": 1023},
                        "release overclaim",
                    )
                rows.append(
                    {
                        "input": name,
                        "arm": arm,
                        "pages": row["tools"]["source"],
                        "sql": row["tools"]["sql"],
                        "result": result,
                    }
                )
    return rows


def report():
    counts = counters(CACHE)
    return {
        "method": VERSION,
        "mode": "scripted CPU checks only",
        "end_to_end": matrix(counts),
        "issue_regression": controls(counts),
        "rq1": pairs(counts),
        "rq2": plans(counts),
        "model_calls": 0,
        "formal_runs": 0,
    }


if __name__ == "__main__":
    emit(report())
