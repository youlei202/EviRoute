"""Public development inputs only. Keep the manifest and perturbations out of the solver."""

import json
from contextlib import contextmanager
from dataclasses import dataclass
from itertools import combinations
from time import perf_counter_ns

import duckdb
import sqlglot
import t84
import t88
import t893b as method
from sqlglot import exp
from t73_catalog import BASE, CACHE, PUBLIC, require, valid
from t73_models import index, load_blob
from t73_replay import quote, render
from t73_structure import digest

OUT = BASE.parent / "t893b"
WAREHOUSE = ("retail", "sites")
ALL = (*WAREHOUSE, "beans")


@dataclass(frozen=True)
class Task:
    text: str
    roster: str
    keys: tuple

    def compile(self):
        return method.compile_audit(self.text, self.roster, self.keys)


def parse(s):
    return sqlglot.parse_one(s, read="duckdb")


def variants(text):
    """Independent enumeration on full SQL. The frozen T8.4 rewrite is the oracle."""
    t = parse(text)
    sites = [t84.position(j) for j in t.find_all(exp.Join)]
    require(sites, "no ground-truth edit")
    return [text] + [t84.rewrite(t, [p]) for p in sites]


def warehouse(db, kind):
    data = json.loads((BASE / "catalog.json").read_bytes())[PUBLIC]
    pin = data["databases"]["warehouse"]
    path = CACHE / "warehouse.duckdb"
    require(valid(path, pin), "changed published database")
    stored = (t84.OUT / "plan.json").read_bytes()
    from hashlib import sha256

    require(sha256(stored).hexdigest() == t88.PLAN, "different edit registry")
    files = index()["warehouse"]
    contracts = json.loads((BASE.parent / "t88/public.json").read_bytes())["contracts"]
    for p, phrases in t88.TEXT.items():
        require(
            files[p] == contracts["source_blobs"][p]
            and all(s in load_blob(files[p]).decode() for s in phrases),
            "business requirement changed",
        )
    target = t88.RETAIL if kind == "retail" else t88.SITES
    source, keys, _ = t88.SPECS[target]
    (p,) = [k for k in files if k.endswith("/" + target + ".sql")]
    root = digest([PUBLIC, data["commit"], pin["sha256"], "warehouse", p, files[p]])
    rec = json.loads(stored)["models"][root]
    raw, refs, _ = render(load_blob(files[p]).decode(), {}, set())
    t = parse(raw)
    edits = t84.choices(root, {root: t})
    require(
        rec["selected"] == list(edits)[:2] and rec["legal_positions"] == len(edits),
        "changed edit order",
    )
    db.execute("ATTACH '" + str(path).replace("'", "''") + "' AS from_src (READ_ONLY)")
    for rel in sorted([*refs, target]):
        (schema,) = [
            row[0]
            for row in db.execute(
                "select table_schema from information_schema.tables where table_catalog='from_src' and table_name=?",
                [rel],
            ).fetchall()
        ]
        db.execute(
            f"CREATE TABLE {quote('t73_' + rel)} AS SELECT * FROM from_src.{quote(schema)}.{quote(rel)}"
        )
    db.execute("detach from_src")
    changes = [edits[k][1] for k in rec["selected"]]
    tasks = {
        f"{kind}.{j}": Task(t84.rewrite(t, changes[:j]), "t73_" + source, tuple(keys))
        for j in range(len(changes) + 1)
    }
    return tasks, "t73_" + target


def beans(db):
    from t893b_beans import load

    text, roster, keys = load(db)
    t = parse(text)
    sites = [t84.position(j) for j in t.find_all(exp.Join)]
    require(len(sites) == 2, "expected two independent joins")
    choices = [v for n in range(3) for v in combinations(sites, n)]
    return {
        f"beans.{i}": Task(t84.rewrite(t, paths), roster, keys)
        for i, paths in enumerate(choices)
    }, None


def assert_keys(db, sql, roster, keys):
    k = ",".join(map(quote, keys))
    a = f"SELECT {k} FROM ({sql}) v"
    b = f"SELECT {k} FROM {quote(roster)}"
    for x, y in ((a, b), (b, a)):
        require(
            not db.execute(f"SELECT EXISTS ({x} EXCEPT ALL {y})").fetchone()[0],
            "source keys differ",
        )


def check_types(db, a):
    """Disallow implicit conversions that could merge distinct right buckets."""
    prefix = "WITH " + ",".join(a.ctes) + " " if a.ctes else ""
    probes = []
    for b in a.branches:
        q = quote
        ptype = db.execute(
            f"DESCRIBE SELECT {q(b.probe)} FROM {q(a.source)}"
        ).fetchone()[1]
        rtype = db.execute(
            f"DESCRIBE {prefix}SELECT {q(b.column)} FROM {q(b.relation)}"
        ).fetchone()[1]
        require(
            ptype == rtype
            and ptype
            in {"DATE", "VARCHAR", "BIGINT", "INTEGER", "SMALLINT", "TIMESTAMP"},
            "implicit comparison or unverified type",
        )
        probes.append(ptype)
    return probes


@contextmanager
def dataset(kind):
    require(
        kind in ALL
        and duckdb.__version__ == "1.4.3"
        and sqlglot.__version__ == "30.40.0",
        "setup",
    )
    cfg = {**t84.CFG, "python_enable_replacements": False}
    del cfg["enable_external_access"]
    with duckdb.connect(":memory:", config=cfg) as db:
        start = perf_counter_ns()
        tasks, target = beans(db) if kind == "beans" else warehouse(db, kind)
        db.execute("SET enable_external_access=false")
        db.execute("SET lock_configuration=true")
        load_ns = perf_counter_ns() - start
        task = next(iter(tasks.values()))
        start = perf_counter_ns()
        n = method.attest(db, task.roster, task.keys)
        cert_ns = perf_counter_ns() - start
        yield (
            db,
            tasks,
            {"n": n, "load_ns": load_ns, "cert_ns": cert_ns, "published": target},
        )


def perturbed(db, task):
    """Controlled data changes at the last materialization boundary.

    Every branch gets the same neutral view of its input table. No SQL text,
    column or name reveals which branches have a perturbation.
    """
    a = task.compile()
    prefix = "WITH " + ",".join(a.ctes) + " " if a.ctes else ""
    for i, b in enumerate(a.branches):
        db.execute(
            f"CREATE TEMP TABLE ref{i} AS {prefix}SELECT * FROM {quote(b.relation)}"
        )
    for chosen, mode in [
        ((i,), m) for i in range(len(a.branches)) for m in ("gap", "copy", "both")
    ] + [(tuple(range(len(a.branches))), "all")]:
        t = parse(task.text)
        joins = list(t.find_all(exp.Join))
        require(len(joins) == len(a.branches), "unrecognized branch")
        for i, (b, j) in enumerate(zip(a.branches, joins, strict=True)):
            k = quote(b.column)
            probe = quote(b.probe)
            keep = f"{k} IS DISTINCT FROM (SELECT min({probe}) FROM {quote(a.source)})"
            duplicate = f"{k}=(SELECT max({probe}) FROM {quote(a.source)})"
            body = f"SELECT * FROM ref{i}"
            if i in chosen and mode != "copy":
                body += " WHERE " + keep
            if i in chosen and mode != "gap":
                body += f" UNION ALL SELECT * FROM ref{i} WHERE " + duplicate
            db.execute(f"CREATE OR REPLACE TEMP TABLE input{i} AS " + body)
            require(j.this.name == b.relation and j.this.alias, "ambiguous change")
            j.this.set("this", exp.to_identifier(f"input{i}"))
        yield f"{mode}.{chosen[0] + 1}", Task(t84.sql(t), task.roster, task.keys)
