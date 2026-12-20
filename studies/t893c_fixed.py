"""Post-hoc development replication, kept separate from the original registration."""

import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import t893c as run
from t73_catalog import emit, require
from t893c_method import Unsupported, explore
from t893c_review import metrics, read, totals, truth_for, verify

OUT = run.OUT / "fixed"
FIRST = ContextVar("first")
SELECT = """Use {"explore":{"target":"report"}} to choose the report. Its unique declared upstream table and ordered business key are bound by the tool from the given information. This tool derives and evaluates the current and all single-switch variants. It returns rows of (variant, missing, extra). Each successful request costs two reads, including a fresh roster check. Only this tool and submit are available."""
TASK = (
    run.TASK
    + "\nYou must call the tool before submitting. Use only actual results returned by the tool."
)
original_schema = run.schema


def resolve(db, request, *, target, text, roster, keys, arm):
    if request != {"target": target} or not isinstance(roster, str) or not roster:
        raise Unsupported("unknown target or no unique upstream roster")
    return explore(
        db,
        {"target": target, "roster": roster, "keys": list(keys)},
        target=target,
        text=text,
        roster=roster,
        keys=keys,
        arm=arm,
    )


def schema(arm, final):
    first = FIRST.get()
    FIRST.set(False)
    if final:
        return original_schema(arm, True)
    tool = (
        run.obj(sql=run.TEXT)
        if arm == "B"
        else run.obj(explore=run.obj(target=run.TEXT))
    )
    return tool if first else {"anyOf": [tool, original_schema(arm, True)]}


@contextmanager
def adapter():
    # Dedicated CLI process, one context for both worker threads. The prior
    # collector and the initial verification process never import this adapter.
    with (
        patch.object(run, "schema", schema),
        patch.object(run, "explore", resolve),
        patch.object(run, "TASK", TASK),
        patch.object(run, "EXPLORE", SELECT),
    ):
        yield


def key(case):
    return "fixed." + case


def registration(create=False):
    base = run.register()
    require(len(list((run.OUT / "trials").glob("oss-*.json"))) == 36, "oss incomplete")
    with adapter():
        inputs = run.registry()["inputs"]
    data = {
        "base": run.digest(base),
        "inputs": {key(c): {a: r[a] for a in "BC"} for c, r in inputs.items()},
        "model": "oss",
        "positions": 18,
        "sources": {
            s: sha256(Path(__file__).with_name(s).read_bytes()).hexdigest()
            for s in ("t893c_fixed.md", "t893c_fixed.py", "t893c_review.py")
        },
    }
    path = OUT / "registry.json"
    if create and not path.exists():
        require(not list((OUT / "trials").glob("*.json")), "unregistered run")
        run.save(path, data)
    require(read(path) == data, "different replication")
    return data


def lane(parity, reg, count):
    with run.connection() as call:
        for kind in run.ALL:
            with run.snapshot(kind) as (db, tasks, meta):
                for case, t in tasks.items():
                    arm = "BC"[(parity + run.CASES.index(case)) % 2]
                    path = OUT / "trials" / f"oss-{key(case)}-{arm}.json"
                    if path.exists():
                        require(
                            read(path)["registration"] == run.digest(reg), "wrong run"
                        )
                        continue
                    FIRST.set(True)
                    row = run.trial(db, t, key(case), arm, "oss", call, count, reg)
                    row["setup"] = {k: meta[k] for k in ("cert_ns", "load_ns")}
                    run.save(path, row)
                    print(
                        row["slot"],
                        len(row["steps"]),
                        row["paid"],
                        row["generated"],
                        flush=True,
                    )


def collect():
    reg = registration()
    count = run.setup()
    with adapter(), ThreadPoolExecutor(max_workers=2) as pool:
        jobs = [pool.submit(lane, i, reg, count) for i in range(2)]
        for job in jobs:
            job.result()


def records():
    rows = {}
    for path in sorted((OUT / "trials").glob("*.json")):
        r = read(path)
        case = r["case"].removeprefix("fixed.")
        require(
            case in run.CASES
            and path.stem == r["slot"] == f"oss-{key(case)}-{r['arm']}"
            and r["profile"] == "oss"
            and r["arm"] in ("B", "C"),
            "bad fixed position",
        )
        rows[path.stem] = r
    require(len(rows) == 18, "incomplete replication")
    return rows


def replay():
    reg = registration()
    count = run.setup()
    answers = read(run.PREV / "checks.json")
    rows = records()
    result = {}
    with adapter():
        for kind in run.ALL:
            with run.snapshot(kind) as (db, tasks, _):
                for case, t in tasks.items():
                    truth_for(t, answers[case])
                    for arm in "BC":
                        r = rows[f"oss-{key(case)}-{arm}"]
                        FIRST.set(True)
                        verify(db, t, r, reg, count)
                        result[r["slot"]] = metrics(r, answers[case])
    return {
        "positions": result,
        "totals": {
            a: totals([x for k, x in result.items() if k.endswith("-" + a)])
            for a in "BC"
        },
    }


if __name__ == "__main__":
    if sys.argv[1:] == ["register"]:
        print(run.digest(registration(True)))
    elif sys.argv[1:] == ["collect"]:
        collect()
    elif sys.argv[1:] == ["replay"]:
        emit(replay())
    else:
        raise SystemExit("expected register, collect or replay")
