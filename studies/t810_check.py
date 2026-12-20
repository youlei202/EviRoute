"""Untimed development cross-check. Never expose an answer file to a plan."""

import json
from hashlib import sha256

import duckdb
import sqlglot
from t73_catalog import emit, require
from t81 import quoted
from t84 import sql as render
from t810_plans import PLANS, execute, preaggregate
from t893b_check import independent
from t893b_inputs import (
    ALL,
    OUT,
    WAREHOUSE,
    assert_keys,
    dataset,
    parse,
    perturbed,
    variants,
)


def digest(text):
    return sha256(text.encode()).hexdigest()


def check_detail(db, audit, n, detail):
    """Match the entire keyed bag, including zeroes and all version numbers."""
    keys = ", ".join(f"{quoted(k)} AS b{i}" for i, k in enumerate(audit.keys))
    expected = " UNION ALL ".join(
        f"SELECT {j} AS candidate,{keys},m{j} AS m FROM ref_ledger" for j in audit.plans
    )
    on = ", ".join(["candidate"] + [f"b{i}" for i in range(len(audit.keys))])
    stats = db.execute(f"""SELECT count(*), count(*) FILTER (WHERE r.m=h.m)
        FROM ({expected}) r FULL OUTER JOIN ({detail}) h USING ({on})""").fetchone()
    total = n * len(audit.plans)
    require(stats == (total, total), "preagg key or multiplicity mismatch")


def verify(db, task, n):
    audit = task.compile()
    versions = variants(task.text)
    # variants keeps the original version verbatim, including layout and aliases.
    require(
        [audit.version(j) for j in audit.plans] == [render(parse(v)) for v in versions],
        "candidate drift",
    )
    sql = {
        p: preaggregate(audit) if p == "preagg" else audit.query(p, n) for p in PLANS
    }
    require(
        all(len(db.extract_statements(s)) == 1 for s in sql.values()), "multi-statement"
    )
    # Fetch all four reports before even creating the verifier's temporary table.
    reports = {p: execute(db, task, p, n) for p in PLANS}
    oracle = independent(db, task, n)
    try:
        ref = dict(zip(audit.labels, oracle, strict=True))
        for p, report in reports.items():
            require(report == ref, f"{p} disagrees with independent per-key replay")
        check_detail(db, audit, n, preaggregate(audit, detail=True))
        on = " AND ".join(f"r.{quoted(k)}=h.b{i}" for i, k in enumerate(audit.keys))
        same = " AND ".join(f"r.m{j}=h.m{j}" for j in audit.plans)
        for grouped in (False, True):
            detail = audit.counts(grouped, detail=True)
            stats = db.execute(f"""SELECT count(*),count(*) FILTER (WHERE {same})
                FROM ref_ledger r FULL OUTER JOIN ({detail}) h ON {on}""").fetchone()
            require(stats == (n, n), "shared key or multiplicity mismatch")
    finally:
        db.execute("DROP TABLE ref_ledger")
    return {
        "request_sha256": digest(task.text),
        "roster": task.roster,
        "keys": list(task.keys),
        "rows": n,
        "sql_sha256": {p: digest(s) for p, s in sql.items()},
        "counts_verified": n * len(versions),
        "receipt": ref,
        "feasible": [k for k in audit.labels[1:] if ref[k]["pass"]],
    }


def run():
    records = {}
    old = json.loads((OUT / "checks.json").read_bytes())

    def add(key, task, control):
        require(key not in records and key in old, "unexpected or repeated input")
        record = verify(db, task, meta["n"])
        record["controlled_input_change"] = control
        require(
            all(v == old[key][k] for k, v in record.items() if k in old[key]),
            f"drift on {key}",
        )
        records[key] = record

    for kind in ALL:
        with dataset(kind) as (db, tasks, meta):
            orig = next(iter(tasks.values()))
            assert_keys(db, orig.text, meta["published"] or orig.roster, orig.keys)
            assert_keys(db, orig.text, orig.roster, orig.keys)
            for key, task in tasks.items():
                add(key, task, False)
            if kind in WAREHOUSE:
                for key, task in perturbed(db, orig):
                    add(kind + "." + key, task, True)
    require(records.keys() == old.keys(), "incomplete panel")
    panels = {}
    for label, controlled in [("main", False), ("sensitivity", True)]:
        keys = [
            k for k, v in records.items() if v["controlled_input_change"] == controlled
        ]
        panels[label] = {
            "states": keys,
            "versions": sum(len(records[k]["receipt"]) for k in keys),
            "key_versions": sum(records[k]["counts_verified"] for k in keys),
        }
    return {
        "version": "T8.10.0",
        "duckdb": duckdb.__version__,
        "sqlglot": sqlglot.__version__,
        "plans": PLANS,
        "panels": panels,
        "states": records,
    }


if __name__ == "__main__":
    emit(run())
