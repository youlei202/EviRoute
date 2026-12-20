"""One fixed development generation per distinct public request. No answers in payloads."""

import json
import re
import sys
from hashlib import sha256
from threading import Timer

import duckdb
import sqlglot
import step4_readonly as guard
from sqlglot import exp
from step4_tool_smoke import PROFILES
from t73_catalog import emit, require
from t73_replay import quote
from t893b_inputs import ALL, OUT, WAREHOUSE, dataset, perturbed

SYSTEM = """You are an expert DuckDB 1.4.3 SQL investigator. Return ONE self-contained read-only SELECT (WITH and UNION ALL allowed), only SQL. Compute a complete counterfactual audit, not a guess. Do not use external data or extensions."""
TASK = """The entire upstream roster is in scope. Every listed business key must occur exactly once in the output. The upstream key was certified unique and non-null. Audit the supplied SQL as it stands (variant 0) AND every single switch of one ordinary equality INNER JOIN to LEFT JOIN or LEFT JOIN to INNER JOIN in the report join block (variants 1..k in written join order). Keep every other condition unchanged. Joins to right inputs do not change the business key. Return one row per variant in three integer columns (variant number, missing copies, excess copies), including zeros. No other output.
For each roster key with multiplicity m, missing is max(1-m,0), excess is max(m-1,0). Never use just a net count. Since key identity is preserved, a strong direct approach uses COUNT(*) and COUNT(DISTINCT key) for each variant (in DuckDB COUNT(DISTINCT (col1,col2)) for composite keys), missing = roster size minus distinct keys, excess = rows minus distinct keys. You may project just keys and reuse CTEs. Or preaggregate right matches by the real join columns, using n for INNER and greatest(1,n) for LEFT, with zero if no match. Check that SQL aliases and column names bind, handle NULLs and duplicates, and include all variants. Only the following physical tables exist. CTE names are local to the supplied statement."""


def make_request(db, task):
    tree = sqlglot.parse_one(task.text, read="duckdb")
    local = {c.alias.lower() for c in tree.ctes}
    tables = sorted(
        {t.name for t in tree.find_all(exp.Table) if t.name.lower() not in local}
    )
    schema = {
        k: [[x[0], x[1]] for x in db.execute("DESCRIBE " + quote(k)).fetchall()]
        for k in tables
    }
    content = (
        TASK
        + "\n"
        + json.dumps(
            {
                "upstream": task.roster,
                "business_key": task.keys,
                "tables": schema,
                "report_sql": task.text,
            },
            sort_keys=True,
        )
    )
    req = {
        "model": "Qwen3.6-27B",
        "seed": 11,
        **PROFILES["qwen3.6-27b"],
        "messages": [
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": content},
        ],
    }
    return sha256(json.dumps(req, sort_keys=True).encode()).hexdigest(), req, tables


def all_tasks():
    for kind in ALL:
        with dataset(kind) as (db, tasks, m):
            for label, t in tasks.items():
                yield db, label, t, m["n"]
            if kind in WAREHOUSE:
                for name, t in perturbed(db, next(iter(tasks.values()))):
                    yield db, kind + "." + name, t, m["n"]


def prompts():
    packets = {}
    for db, _, task, _ in all_tasks():
        key, req, _ = make_request(db, task)
        packets[key] = req
    return packets


def query(db, tables, content):
    fence = re.fullmatch(
        r"\s*```(?:duckdb|sql)?\s*(.+?)\s*```\s*", content, re.IGNORECASE | re.DOTALL
    )
    text = fence[1] if fence else content
    # Include DuckDB row constructors in the read-only allowlist for composite keys.
    # Isolated local dev process, without external access or replacement scans.
    timer = Timer(5, db.interrupt)
    try:
        timer.start()
        stmt = guard._statement(db, set(tables), text)
        result = db.execute(stmt).fetchmany(101)
        return result
    finally:
        timer.cancel()
        timer.join()


def score():
    model = json.loads((OUT / "qwen.json").read_bytes())
    answers = json.loads((OUT / "checks.json").read_bytes())
    results = {}
    guard._NODES = guard._NODES | {"tuple", "struct"}
    guard._FUNCTIONS = guard._FUNCTIONS | {"row", "struct_pack"}
    for db, k, task, n in all_tasks():
        key, _, tables = make_request(db, task)
        r = model[key]
        require(
            sha256(task.text.encode()).hexdigest() == answers[k]["request_sha256"],
            "task drift",
        )
        status = r["status"]
        if status == "ok":
            try:
                got = query(db, tables, r["content"])
            except (duckdb.Error, guard._Rejected, sqlglot.errors.SqlglotError) as exc:
                status = type(exc).__name__
            else:
                correct = [
                    (j, *answers[k]["receipt"][label]["after"])
                    for j, label in enumerate(task.compile().labels)
                ]
                if any(
                    len(t) != 3
                    or any(
                        x is None or isinstance(x, (str, bool)) or x != int(x)
                        for x in t
                    )
                    for t in got
                ):
                    status = "shape"
                else:
                    status = "exact" if sorted(got) == correct else "mismatch"
        results[k] = {"request": key, "outcome": status}
    require(
        set(answers) == set(results)
        and set(model) == {r["request"] for r in results.values()},
        "model coverage",
    )
    return results


if __name__ == "__main__":
    emit(prompts() if "--prompts" in sys.argv else score())
