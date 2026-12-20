"""S1: first seal the public one-shot SQL deliveries, then score in a separate process."""
import csv
import platform
import sys
from collections import defaultdict
from pathlib import Path

import duckdb
import sqlglot
from phase5_rq1_prepare import CFG, LOCAL, OUT as OLD, ROOT, check, connect, digest, read, task_from, write
from t81 import quoted

PLAN = OLD.parent / "rq_supplement_v1"
OUT = OLD.parent / "rq_supplement_v1_s1"
LOCK = "2edbc0a3fb6dea6d1c3ba84ad864bca5ff3faa56e7672438b6d6690fca661f46"


def sha(p):
    return digest(p.read_bytes())


def manifest(path):
    return dict((p, h) for h, p in (line.split("  ", 1) for line in path.read_text().splitlines()))


def verify_files(path):
    for name, expected in manifest(path).items():
        assert sha(ROOT / name) == expected, name


def tasks():
    check()
    assert sha(PLAN / "SHA256SUMS") == LOCK
    verify_files(PLAN / "SHA256SUMS")
    verify_files(OLD.parent / "t810/SHA256SUMS")
    pins = manifest(OLD / "SHA256SUMS")
    for name in ("prompts.json", "inputs.sha256", "score.sha256"):
        p = OLD / name
        assert sha(p) == pins[str(p.relative_to(ROOT))]
    verify_files(OLD / "inputs.sha256")
    verify_files(OLD / "score.sha256")
    with (PLAN / "rq1.csv").open() as f:
        jobs = list(csv.DictReader(f))
    assert len(jobs) == len({r["request"] for r in jobs}) == 15
    return jobs


def generate(jobs):
    # This path reads public prompts only, with no DB connection, labels or reference data.
    prompts = read(OLD / "prompts.json")
    sql_dir = OUT / "sql"
    sql_dir.mkdir(parents=True, exist_ok=False)
    info = {}
    for job in jobs:
        req = job["request"]
        task, tables = task_from(prompts[req])
        assert task.roster in tables
        audit = task.compile()
        # Supply a scalar query in place of the timed replay's certified integer.
        n = f"(SELECT count(*) FROM {quoted(task.roster)})"
        sql = audit.replay(n)
        path = sql_dir / (req + ".sql")
        with path.open("x") as f:
            f.write(sql + "\n")
        info[req] = dict(slot=job["slot"], sql_sha256=sha(path), labels=audit.labels,
                         versions=[digest(audit.version(j).encode()) for j in audit.plans])
    write(OUT / "inventory.json", info)
    write(OUT / "sealed.json", dict(plan=LOCK, inventory=sha(OUT / "inventory.json"),
                                    runner=sha(Path(__file__)), prompts=sha(OLD / "prompts.json"),
                                    python=platform.python_version(), duckdb=duckdb.__version__,
                                    sqlglot=sqlglot.__version__, config=CFG))
    print("sealed", len(info), "requests,", sum(len(i["versions"]) for i in info.values()), "versions")


def deliveries(jobs):
    seal = read(OUT / "sealed.json")
    assert seal["plan"] == LOCK and seal["runner"] == sha(Path(__file__))
    assert seal["prompts"] == sha(OLD / "prompts.json") and seal["config"] == CFG
    assert seal["inventory"] == sha(OUT / "inventory.json")
    inv = read(OUT / "inventory.json")
    assert set(inv) == {r["request"] for r in jobs}
    for r in jobs:
        req = r["request"]
        path = OUT / "sql" / (req + ".sql")
        assert inv[req]["slot"] == r["slot"] and inv[req]["sql_sha256"] == sha(path)
        inv[req]["sql"] = path.read_text()
    return inv


def score(jobs):
    submissions = deliveries(jobs)
    from phase5_rq1_score import solve

    verify_files(OLD / "SHA256SUMS")
    ref, snaps = read(OLD / "reference.json"), read(OLD / "snapshots.json")
    prompts = read(OLD / "prompts.json")
    assigned = defaultdict(list)
    for r in jobs:
        req = r["request"]
        states = r["states"].split("|")
        assert len(states) == int(r["bindings"]) == len(set(states))
        assert set(states) == set(ref["states"][req])
        for state in states:
            assigned[state].append(req)
    assert set(assigned) == set(snaps) and sum(map(len, assigned.values())) == 1047
    raw = OUT / "observations"
    raw.mkdir(exist_ok=False)
    for state, reqs in assigned.items():
        entry = snaps[state]
        assert sorted(reqs) == sorted(entry["requests"])
        path = LOCAL / (state + ".duckdb")
        assert sha(path) == entry["sha256"], state
        records = {}
        with connect(path) as db:
            actual = sorted(x[0] for x in db.execute("SHOW TABLES").fetchall())
            for req in reqs:
                _, tables = task_from(prompts[req])
                assert actual == tables
                delivery = submissions[req]
                expected = ref["states"][req][state]["after"]
                result = solve(db, tables, delivery, expected, wide=False)
                if delivery["versions"] != ref["versions"][req]:
                    result["flags"].insert(0, "inventory")
                records[req] = result
        write(raw / (state + ".json"), records)
    print("scored", len(assigned), "snapshots")


if __name__ == "__main__":
    if sys.argv[1:] not in (["generate"], ["score"]):
        raise SystemExit("Use generate first, then score in another process.")
    {"generate": generate, "score": score}[sys.argv[1]](tasks())
