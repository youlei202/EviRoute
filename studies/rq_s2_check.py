"""Untimed S2 equivalence check. Execute both candidates before creating the oracle."""
import json
import platform
import sys
from collections import Counter, defaultdict
from pathlib import Path

import duckdb
import sqlglot
from phase5_rq1_prepare import CFG, LOCAL, ROOT, connect, digest, read, task_from, write
from rq_s1_replay import OLD, PLAN, sha, tasks, verify_files
from rq_s2_plans import ADDED, execute, query
from t81 import quoted
from t893b import attest
from t893b_check import independent

OUT = OLD.parent/"rq_supplement_v1_s2"
SOURCES = ("rq_s2_check", "rq_s2_plans", "rq_s1_replay", "phase5_rq1_prepare",
           "t810_plans", "t893b", "t893b_inputs", "t893b_check", "t84", "t81")


def provenance():
    return dict(python=platform.python_version(), duckdb=duckdb.__version__,
                sqlglot=sqlglot.__version__, config=CFG, registration=sha(PLAN/"SHA256SUMS"),
                sources={s:sha(ROOT/"studies"/(s+".py")) for s in SOURCES})


def physical(db, sql):
    plan = dict(db.execute("EXPLAIN (FORMAT JSON) "+sql).fetchall())
    return json.loads(plan["physical_plan"])


def walk(nodes):
    for node in nodes:
        yield node
        yield from walk(node["children"])


def observe(tree):
    nodes = list(walk(tree))
    ops = Counter(n["name"] for n in nodes)
    materialized = []
    for node in nodes:
        if node["name"] != "CTE":
            continue
        meta = node["extra_info"]
        name = meta.get("CTE Name", "")
        if not name.startswith("__rq_shared_counts"):
            continue
        idx = meta.get("Table Index")
        scans = sum(1 for n in nodes if n["name"] == "CTE_SCAN"
                    and idx is not None and n["extra_info"].get("CTE Index") == idx)
        materialized.append(dict(name=name, scans=scans))
    return dict(hash_joins=ops["HASH_JOIN"], materialized=materialized)


def coverage(db, a):
    """Describe existing inputs only, including simultaneous branch misses."""
    prefix = "WITH " + ", ".join(a.ctes) + " " if a.ctes else ""
    cols, joins, nulls, gaps, multiple = [], [], [], [], []
    for i,b in enumerate(a.branches):
        probe,build,rel = quoted(b.probe),quoted(b.column),quoted(b.relation)
        nulls.append(f"s.{probe} IS NULL")
        cols.append(f"EXISTS(SELECT 1 FROM {rel} WHERE {build} IS NULL)")
        joins.append(f"""LEFT JOIN (SELECT {build} AS v, count(*) AS n FROM {rel}
                        GROUP BY 1) t{i} ON t{i}.v=s.{probe}""")
        gaps.append(f"(t{i}.n IS NULL)::INT")
        multiple.append(f"(coalesce(t{i}.n,0)>1)::INT")
    result = db.execute(prefix + f"""SELECT count(*) FILTER(WHERE {' OR '.join(nulls)}),
        count(*) FILTER(WHERE {'+'.join(gaps)}>=2),
        count(*) FILTER(WHERE {'+'.join(multiple)}>=2),
        {','.join(cols)} FROM {quoted(a.source)} s {' '.join(joins)}""").fetchone()
    return dict(null_probe_rows=result[0], multi_gap_rows=result[1], multi_fanout_rows=result[2],
                null_build=any(result[3:]), composite=len(a.keys)>1)


def check_keys(db, a, plan, detail, n):
    # The independent ledger has exactly one non-null row per key. A full join
    # and both counts detect missing, extra, repeated and mismatched key rows.
    cols = [f"b{i}" for i in range(len(a.keys))]
    if plan == "shared_cte":
        keys = ",".join(f"{quoted(k)} AS {c}" for k,c in zip(a.keys,cols,strict=True))
        expected = " UNION ALL ".join(
            f"SELECT {j} AS candidate,{keys},m{j} AS m FROM ref_ledger" for j in a.plans)
        source = f"({expected}) r FULL OUTER JOIN ({detail}) h USING(candidate,{','.join(cols)})"
        equal, units = "r.m=h.m", n * len(a.plans)
    else:
        on = " AND ".join(f"r.{quoted(k)}=h.{c}" for k,c in zip(a.keys,cols,strict=True))
        source = f"ref_ledger r FULL OUTER JOIN ({detail}) h ON {on}"
        equal = " AND ".join(f"r.m{j}=h.m{j}" for j in a.plans)
        units = n
    total, matched = db.execute(
        f"SELECT count(*),count(*) FILTER(WHERE {equal}) FROM {source}").fetchone()
    return dict(total=total, matched=matched, expected=units,
                comparisons=n*len(a.plans), ok=total==matched==units)


def check_one(db, task, req, state, saved, archive):
    a = task.compile()
    n = attest(db, task.roster, task.keys)
    assert len(set(a.labels)) == len(a.plans)
    versions = [digest(a.version(j).encode()) for j in a.plans]
    assert versions == saved["versions"][req]
    reports, plans, sqls = {}, {}, {}
    for plan in ADDED:
        result = reports[plan] = {}
        try:
            sql = query(a, plan, n)
            detail = query(a, plan, n, detail=True)
            assert len(db.extract_statements(sql)) == len(db.extract_statements(detail)) == 1
            sqls[plan] = dict(sql=sql, detail=detail)
            result["sql_sha256"] = digest(sql.encode())
            result["detail_sha256"] = digest(detail.encode())
            result["receipt"] = execute(db, task, plan, n)
            plans[plan] = physical(db, sql)
            result["explain"] = observe(plans[plan])
        except Exception as exc:
            result["error"] = repr(exc)
    # No reference table is visible during either candidate execution.
    oracle = dict(zip(a.labels, independent(db,task,n), strict=True))
    try:
        assert saved["states"][req][state] == dict(n=n, after=[v["after"] for v in oracle.values()])
        feasible = [k for k in a.labels[1:] if oracle[k]["pass"]]
        if state in archive:
            old = archive[state]
            assert old["receipt"] == oracle and old["feasible"] == feasible
        for plan,rec in reports.items():
            if "error" in rec:
                continue
            try:
                rec["receipt_ok"] = rec["receipt"] == oracle
                rec["feasible"] = [k for k in a.labels[1:] if rec["receipt"][k]["pass"]]
                rec["keys"] = check_keys(db, a, plan, sqls[plan]["detail"], n)
                rec["ok"] = rec["keys"]["ok"] and rec["receipt_ok"] and rec["feasible"] == feasible
            except Exception as exc:
                rec["error"] = repr(exc)
    finally:
        db.execute("DROP TABLE ref_ledger")
    if state in archive or state == "W000":
        write(OUT/"plans"/f"{req}-{state}.json", dict(generated=sqls, physical=plans))
    return dict(request=req, state=state, n=n, labels=a.labels, oracle=oracle, feasible=feasible,
                coverage=coverage(db,a), reports=reports)


def run():
    jobs = tasks()
    verify_files(OLD/"SHA256SUMS")
    verify_files(OLD.parent/"phase5_rq2/SHA256SUMS")
    saved = read(OLD/"reference.json")
    archive = read(OLD.parent/"phase5_rq2/verified.json")
    prompts, snaps = read(OLD/"prompts.json"), read(OLD/"snapshots.json")
    assigned = defaultdict(list)
    for r in jobs:
        for state in r["states"].split("|"):
            assigned[state].append(r["request"])
    assert set(assigned)==set(snaps) and len(assigned)==279
    assert len(archive)==23 and set(archive)<=set(snaps)
    OUT.mkdir(exist_ok=False)
    (OUT/"plans").mkdir()
    write(OUT/"environment.json",provenance())
    count, failed = 0, 0
    with (OUT/"checks.jsonl").open("x") as f:
        for state, reqs in assigned.items():
            path = LOCAL/(state+".duckdb")
            assert sorted(reqs)==sorted(snaps[state]["requests"]) and sha(path)==snaps[state]["sha256"]
            with connect(path) as db:
                tables = sorted(r[0] for r in db.execute("SHOW TABLES").fetchall())
                for req in reqs:
                    task, allowed = task_from(prompts[req])
                    assert tables == allowed
                    record = check_one(db,task,req,state,saved,archive)
                    f.write(json.dumps(record,sort_keys=True,allow_nan=False)+"\n")
                    f.flush()
                    count += 1
                    failed += sum(not r.get("ok") for r in record["reports"].values())
            if state in archive or state.endswith("00"):
                print(state,count,failed,flush=True)
    assert count==1047 and read(OUT/"environment.json")==provenance()
    print("bindings",count,"failed plan checks",failed)
    if failed:
        sys.exit(1)


if __name__=="__main__":
    run()
